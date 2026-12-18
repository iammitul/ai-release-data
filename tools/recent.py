"""Keeps a short list of the models added to catalog.json in the last few days.

Usage: recent.py <old catalog.json> <new catalog.json> <recent.json>

Each entry records when this job first saw the model, so a reader can pick up
what is new without downloading the whole catalog.
"""
import datetime
import json
import sys

KEEP_DAYS = 7


def load(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def main(old_path, new_path, out_path):
    old = load(old_path, None)
    new = load(new_path, None)
    if not isinstance(new, dict) or not new:
        return
    now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    recent = load(out_path, {})
    entries = [e for e in recent.get("models", []) if isinstance(e, dict) and e.get("id")]
    cutoff = (now - datetime.timedelta(days=KEEP_DAYS)).isoformat()
    entries = [e for e in entries if e.get("seen", "") >= cutoff]
    known = {e["id"] for e in entries}

    # No earlier catalog to compare with: start the list empty rather than call everything new.
    added = [] if not isinstance(old, dict) else [i for i in new if i not in old and i not in known]
    for i in added:
        m = new[i]
        entries.append({
            "id": i,
            "name": m.get("name", i),
            "lab": m.get("lab", ""),
            "date": m.get("release_date", ""),
            "seen": now.isoformat(),
        })

    if not added and recent.get("models") == entries:
        return  # Nothing changed; leave the file alone so no commit is made.
    out = {"updated": now.isoformat() if added else recent.get("updated", now.isoformat()), "models": entries}
    with open(out_path, "w") as f:
        json.dump(out, f, separators=(",", ":"))
        f.write("\n")
    print("recent:", len(added), "added,", len(entries), "kept")


if __name__ == "__main__":
    main(*sys.argv[1:4])
