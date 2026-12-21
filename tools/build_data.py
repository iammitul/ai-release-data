"""Builds models.json and catalog.json from a checkout of the open source models.dev catalog.

Usage: python3 tools/build_data.py <path to models.dev checkout> <output folder>
Both use the same shape as https://models.dev/models.json, trimmed to a few fields.

- models.json: only what models.dev's own models.json lists. Kept for older readers.
- catalog.json: models.json plus the models models.dev marks "v2_only" (most new image, video,
  voice and live models, and some chat models), which its models.json leaves out. Newer
  readers use this one. Kinds nobody follows (decision, embedding, reranking, extraction) are
  left out of the v2-only extras.

Anything that could make us miss releases again goes to health.txt, which the workflow turns
into a failed run (and an email): a model type or a hiding flag we have not seen before, or
no new model for a long time.
"""
import sys, os, json, tomllib, datetime
import official
root, out = sys.argv[1], sys.argv[2]
def mod(m):
    if m == "application/pdf": return "pdf"
    if m in ("decision", "embedding", "reranking"): return "text"
    return m.split("/")[0]
def uniq(xs):
    r = []
    for x in xs:
        if x not in r: r.append(x)
    return r
KNOWN_TYPES = {"chat", "image", "video", "embedding", "speech", "transcription", "reranking",
               "realtime", "audio", "decision", "extraction"}
V2_SKIP = {"decision", "embedding", "reranking", "extraction"}
KNOWN_FLAGS = {"open_weights", "v2_only"}
STALE_DAYS = 10
problems = []
# Lab display names, from each lab's lab.toml ("ByteDance Seed"). A reader may use its own
# list first and falls back to this, so a new lab never shows as a raw folder name.
lab_names = {}
labs_dir = os.path.join(root, "labs")
for lab in (os.listdir(labs_dir) if os.path.isdir(labs_dir) else []):
    f = os.path.join(labs_dir, lab, "lab.toml")
    if os.path.exists(f):
        name = tomllib.load(open(f, "rb")).get("name")
        if name: lab_names[lab] = name
models, catalog = {}, {}
for d, _, fs in os.walk(os.path.join(root, "models")):
    for f in fs:
        if not f.endswith(".toml"): continue
        p = os.path.join(d, f)
        t = tomllib.load(open(p, "rb"))
        mid = os.path.relpath(p, os.path.join(root, "models"))[:-5].replace(os.sep, "/")
        kind = t.get("type", "chat")
        if kind not in KNOWN_TYPES:
            problems.append(f"New model type '{kind}' in {mid}: decide whether to include it (KNOWN_TYPES, V2_SKIP).")
        for k, v in t.items():
            if isinstance(v, bool) and k not in KNOWN_FLAGS and v:
                problems.append(f"New flag '{k} = true' in {mid}: check whether it hides models from models.json.")
        v2 = t.get("v2_only") is True
        if kind == "decision" or (v2 and kind in V2_SKIP): continue
        if not t.get("release_date"):
            problems.append(f"{mid} has no release date, so it is left out: find its date or ask models.dev to add one.")
            continue
        m = {"id": mid, "name": t["name"], "description": t.get("description", ""), "release_date": str(t["release_date"]),
             "open_weights": bool(t.get("open_weights", False)),
             "modalities": {"input": uniq(map(mod, t.get("modalities", {}).get("input", []))),
                            "output": uniq(map(mod, t.get("modalities", {}).get("output", [])))}}
        if t.get("type") and t["type"] != "audio": m["type"] = t["type"]
        if t.get("limit"): m["limit"] = {k: v for k, v in t["limit"].items() if k in ("context", "output")}
        if t.get("license"): m["license"] = t["license"]
        if t.get("links"): m["links"] = [{k: l[k] for k in ("label", "url", "type") if k in l} for l in t["links"]]
        if t.get("benchmarks"): m["benchmarks"] = [{k: b[k] for k in ("name", "score", "metric") if k in b} for b in t["benchmarks"]]
        if t.get("capabilities", {}).get("reasoning", {}).get("supported"): m["reasoning"] = True
        if not v2:
            models[mid] = dict(m)
        if mid.split("/")[0] in lab_names:
            m["lab"] = lab_names[mid.split("/")[0]]
        catalog[mid] = m
# Confirmed releases models.dev doesn't list yet (often partner-only models), kept by hand in
# tools/manual_models.json. Catalog only, never models.json. An entry steps aside on its own
# once models.dev lists the same model (official.same_model),
# so nothing shows twice; the log then says it can be deleted from the file.
manual_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "manual_models.json")
if os.path.exists(manual_file):
    for m in json.load(open(manual_file)):
        mid = m["id"]
        lab = mid.split("/")[0]
        if any(official.same_model(lab, m["name"], m["release_date"], k, c["name"], c["release_date"]) for k, c in catalog.items()):
            print(f"models.dev now lists {m['name']}: it can be removed from manual_models.json")
            continue
        entry = {k: m[k] for k in ("id", "name", "description", "release_date", "open_weights", "modalities",
                                   "limit", "license", "links", "benchmarks", "reasoning") if k in m}
        entry["lab"] = lab_names.get(lab) or m.get("lab", "")
        # Announced, not released to everyone: newer app versions show it that way.
        entry["announced"], entry["unreleased"] = m["release_date"], True
        catalog[mid] = entry
if len(models) < 50 or len(catalog) < len(models):
    sys.exit(f"Only {len(models)} models ({len(catalog)} in the catalog) found, refusing to write")
os.makedirs(out, exist_ok=True)
for name, data in (("models.json", models), ("catalog.json", catalog)):
    json.dump(dict(sorted(data.items())), open(os.path.join(out, name), "w"), ensure_ascii=False, separators=(",", ":"))
newest = max(m["release_date"] for m in catalog.values())
age = (datetime.date.today() - datetime.date.fromisoformat(newest[:10])).days
if age > STALE_DAYS:
    problems.append(f"Newest model in the catalog is from {newest} ({age} days ago): models.dev may have moved or changed.")
with open(os.path.join(out, "health.txt"), "w") as f:
    f.write("".join(f"- {x}\n" for x in dict.fromkeys(problems)))
print("models.json:", len(models), "catalog.json:", len(catalog), "newest:", newest, "problems:", len(problems))
