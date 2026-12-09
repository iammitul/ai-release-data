"""Keeps the date each model first appeared in models.dev, shown as "Added" in the app.

Usage: build_added.py <catalog.json> <prev dir> <out dir>

Dates come from three places, earliest wins:
  - tools/added_seed.json: worked out once from the models.dev git history (the day each
    model's file was first committed, under providers/ or models/)
  - prev/added.json: what this job published last time
  - for models first seen in the last few days: the day their file was first committed to
    models.dev, looked up on GitHub (so a skipped run never shifts a date to a later day)
  - today (UTC) for any model id seen for the first time, if that lookup fails
The app decides when a date is worth showing (not before the release date, not the
models.dev launch week), so this file keeps the raw first-seen date.
"""
import datetime
import json
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
UA = {"User-Agent": "ai-release-data (github.com/iammitul/ai-release-data)"}


def load(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def model_ids(catalog):
    # Our catalog.json (rebuilt hourly from the models.dev repo) also lists the v2-only models
    # that models.dev's own models.json leaves out, so it comes first.
    data = load(catalog)
    if not data:
        try:
            raw = urllib.request.urlopen(urllib.request.Request("https://models.dev/models.json", headers=UA), timeout=60).read()
            data = json.loads(raw)
        except Exception as ex:
            print("no catalog and models.dev unreachable", ex)
            data = {}
    return [k for k in data if isinstance(k, str) and "/" in k]


RECHECK_DAYS, MAX_LOOKUPS = 3, 40


def first_commit_day(model_id):
    """The UTC day models.dev first committed this model's file, or None."""
    token = os.environ.get("GH_TOKEN")
    headers = dict(UA, Accept="application/vnd.github+json")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    for path in (f"models/{model_id}.toml",):
        url = f"https://api.github.com/repos/sst/models.dev/commits?sha=dev&per_page=100&path={path}"
        try:
            rows = json.loads(urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30).read())
        except Exception as ex:
            print("lookup failed for", model_id, ex)
            return None
        if rows:
            return rows[-1]["commit"]["committer"]["date"][:10]
    return None


def main(fallback, prev, out):
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    added = {}
    for source in (load(os.path.join(HERE, "added_seed.json")) or {}, (load(os.path.join(prev, "added.json")) or {}).get("added", {})):
        for k, v in source.items():
            if isinstance(v, str) and len(v) == 10 and (k not in added or v < added[k]):
                added[k] = v
    ids = model_ids(fallback)
    fresh = [k for k in ids if k not in added]
    for k in fresh:
        added[k] = today
    # Recent dates may come from a late run; correct them to the real models.dev day.
    since = (datetime.date.fromisoformat(today) - datetime.timedelta(days=RECHECK_DAYS)).isoformat()
    recent = [k for k in ids if added.get(k, "") >= since][:MAX_LOOKUPS]
    fixed = 0
    for k in recent:
        day = first_commit_day(k)
        if day and day < added[k]:
            added[k] = day
            fixed += 1
    print(f"checked {len(recent)} recent dates against models.dev history, corrected {fixed}")
    if not ids and not added:
        print("no models and no previous dates; not writing added.json")
        return
    with open(os.path.join(out, "added.json"), "w") as f:
        json.dump({"updated": int(datetime.datetime.now(datetime.timezone.utc).timestamp()), "added": dict(sorted(added.items()))},
                  f, separators=(",", ":"))
    print(f"added.json: {len(added)} models, {len(fresh)} new today")


if __name__ == "__main__":
    main(*sys.argv[1:4])
