"""Checks for tools/check_publish.py. Run: python3 -I tools/test_check_publish.py PREV_DIR
PREV_DIR is a copy of the feeds branch (any real prices.json works)."""
import copy
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_publish as cp  # noqa: E402

prev_dir = sys.argv[1]
prev = json.load(open(os.path.join(prev_dir, "prices.json")))
NOW = max(c["ts"] for c in prev["changes"]) + 3600
failures = []


def run(name, new, expect_ok, prev_override=None):
    with tempfile.TemporaryDirectory() as p, tempfile.TemporaryDirectory() as o:
        if prev_override != "none":
            with open(os.path.join(p, "prices.json"), "w") as f:
                f.write(prev_override if isinstance(prev_override, str) else json.dumps(prev))
        if new is not None:
            with open(os.path.join(o, "prices.json"), "w") as f:
                f.write(new if isinstance(new, str) else json.dumps(new))
        errs = cp.problems(p, o, now=NOW)
        ok = not errs
        print(("PASS" if ok == expect_ok else "FAIL"), name, errs)
        if ok != expect_ok:
            failures.append(name)


same = copy.deepcopy(prev)
run("unchanged output publishes", same, True)

grown = copy.deepcopy(prev)
grown["changes"].append({"model": "x", "name": "X", "vendor": "OpenAI", "kind": "new", "ts": NOW})
run("one new change publishes", grown, True)

wiped = copy.deepcopy(prev)
wiped["changes"] = []
run("empty history after a glitch is stopped", wiped, False)

half = copy.deepcopy(prev)
half["changes"] = half["changes"][len(half["changes"]) // 2:]
run("losing half the recent changes is stopped", half, False)

old = copy.deepcopy(prev)
for c in old["changes"]:
    c["ts"] = NOW - 200 * 86400
aged_prev = json.dumps(old)
aged_new = copy.deepcopy(old)
aged_new["changes"] = []
run("changes older than 180 days may go", aged_new, True, prev_override=aged_prev)

capped_prev = copy.deepcopy(prev)
base = capped_prev["changes"][0]
capped_prev["changes"] = [dict(base, ts=NOW - 1000 + i, model=f"m{i}") for i in range(400)]
capped_new = copy.deepcopy(capped_prev)
capped_new["changes"] = capped_new["changes"][5:] + [dict(base, ts=NOW, model=f"n{i}") for i in range(5)]
run("the 400 cap may drop the oldest five when five arrive", capped_new, True, prev_override=json.dumps(capped_prev))
too_many = copy.deepcopy(capped_prev)
too_many["changes"] = too_many["changes"][50:] + [dict(base, ts=NOW, model="n")]
run("the cap can't explain 50 lost for one new", too_many, False, prev_override=json.dumps(capped_prev))

run("missing new prices.json is stopped", None, False)
run("broken new prices.json is stopped", "{not json", False)
run("broken previous prices.json is stopped", same, False, prev_override="{not json")
run("first run (no previous) publishes", same, True, prev_override="none")
no_models = copy.deepcopy(prev)
no_models["models"] = []
run("no models is stopped", no_models, False)

# The price job's own fallback (sources down): it saves prev again, which must pass.
fallback = copy.deepcopy(prev)
for m in fallback["models"]:
    m.setdefault("released", "2026-01-01")
run("price sources down, previous list saved again", fallback, True)

print(f"{len(failures)} failed" if failures else "all checks passed")
sys.exit(1 if failures else 0)
