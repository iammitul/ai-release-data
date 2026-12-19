"""Stops a feeds run from publishing over good data with a broken result.

The feeds branch is replaced on every run, so whatever the run saves is all users get.
If the previous output could not be read, the run starts from nothing and would publish an
empty price-change history (and empty caches). This check compares the new output with the
previous one and exits with an error, before anything is published, when the new prices.json
is missing, unreadable, or has lost price changes that are still inside the 180-day window.

Usage: python3 tools/check_publish.py PREV_DIR OUT_DIR
It only reads files and never changes them, so it can't drop data itself.
"""
import json
import os
import sys
import time

DAY = 86400
WINDOW = 180 * DAY  # build_feeds.py keeps changes this long
CAP = 400           # and at most this many


def read(path):
    """The parsed file, None when it doesn't exist. A file that exists but can't be parsed raises."""
    if not os.path.exists(path):
        return None
    with open(path) as f:
        return json.load(f)


def problems(prev_dir, out_dir, now=None):
    now = time.time() if now is None else now
    errs = []
    try:
        prev = read(os.path.join(prev_dir, "prices.json"))
    except Exception as ex:
        return [f"previous prices.json can't be read ({ex})"]
    try:
        new = read(os.path.join(out_dir, "prices.json"))
    except Exception as ex:
        return [f"new prices.json can't be read ({ex})"]
    if prev is None:
        return errs  # first run: nothing to protect
    if new is None:
        return ["new prices.json is missing"]
    if not new.get("models") and prev.get("models"):
        errs.append("new prices.json has no models")
    old_changes = [c for c in prev.get("changes", []) if c.get("ts", 0) >= now - WINDOW]
    kept = {json.dumps(c, sort_keys=True) for c in new.get("changes", [])}
    lost = [c for c in old_changes if json.dumps(c, sort_keys=True) not in kept]
    # The cap drops the oldest entries once new ones arrive; only that many may go.
    added = max(0, len(new.get("changes", [])) - (len(old_changes) - len(lost)))
    allowed = max(0, len(old_changes) + added - CAP)
    if len(lost) > allowed:
        errs.append(f"{len(lost)} of {len(old_changes)} recent price changes would be lost")
    return errs


def main():
    prev_dir, out_dir = sys.argv[1], sys.argv[2]
    errs = problems(prev_dir, out_dir)
    for e in errs:
        print(f"::error::Not publishing: {e}")
    if errs:
        sys.exit(1)
    print("Publish check ok")


if __name__ == "__main__":
    main()
