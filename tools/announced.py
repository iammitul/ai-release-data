"""Keeps announced.json: models found in the labs' own announcements (see official.py).

Usage: announced.py <catalog.json> <announced.json> <announced_state.json> [--offline]

Runs after build_data.py. It never adds models to catalog.json; readers choose to use
announced.json. It does two more things to the catalog, for every reader:
  "announced"     the day the lab announced a listed model, when that was before its release
  "announced_id"  our id for it in announced.json, when models.dev uses another one
An entry that models.dev lists later gets "listed" with the catalog id, so nothing shows twice.
Same model under a very different name: add it to announced_alias.json ("" drops the entry).
"""
import concurrent.futures as cf
import datetime as dt
import html
import json
import os
import re
import sys
import time
import urllib.request

import official

HERE = os.path.dirname(os.path.abspath(__file__))
MAX_AGE = 3        # days: older posts are never treated as news
KEEP_POSTS = 10    # days a checked post is remembered
UA = "Mozilla/5.0 (compatible; ai-release-data; +https://github.com/iammitul/ai-release-data)"
R = "https://raw.githubusercontent.com/Olshansk/rss-feeds/main/feeds/"
A = "https://raw.githubusercontent.com/alan-turing-institute/ai-rss-feeds/refs/heads/main/feeds/"
FEEDS = [
    ("openai", "https://openai.com/news/rss.xml"),
    ("anthropic", R + "feed_anthropic_news.xml"),
    ("google", "https://deepmind.google/blog/rss.xml"),
    ("google", "https://blog.google/innovation-and-ai/technology/ai/rss/"),
    ("google", "https://blog.google/innovation-and-ai/models-and-research/gemini-models/rss/"),
    ("meta", R + "feed_meta_ai.xml"),
    ("mistral", "https://mistral.ai/news/rss"),
    ("cohere", R + "feed_cohere.xml"),
    ("xai", R + "feed_xainews.xml"),
    ("nvidia", "https://blogs.nvidia.com/feed/"),
    ("nvidia", "https://developer.nvidia.com/blog/feed/"),
]
ANTHROPIC = "https://www.anthropic.com/news"


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save(path, data, end="\n", **kw):
    # Written beside the real file first, so a stopped job never leaves half a file.
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, **kw)
        f.write(end)
    os.replace(path + ".tmp", path)


def get(url, limit=4_000_000):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read(limit)


def clean(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def feed_posts(lab, url):
    import feedparser
    out = []
    for e in feedparser.parse(get(url, 20_000_000)).entries:
        t = e.get("published_parsed") or e.get("updated_parsed")
        if t and e.get("link"):
            out.append({"lab": lab, "title": clean(e.get("title")), "url": e["link"],
                        "date": time.strftime("%Y-%m-%d", t), "summary": clean(e.get("summary"))[:800]})
    return out


def anthropic_posts(page=None):
    """Anthropic has no feed. Its news page lists each post as a link holding a date and a title."""
    page = page if page is not None else get(ANTHROPIC).decode("utf-8", "replace")
    out = []
    for m in re.finditer(r"(?is)<article\b.*?</article>|<a\b[^>]*href=\"[^\"]+\".*?</a>", page):
        block = m.group(0)
        date = re.search(r">\s*([A-Z][a-z]{2}) (\d{1,2}), (20\d\d)\s*<", block)
        title = re.search(r"(?is)<h[2-4]\b[^>]*>(.*?)</h[2-4]>", block)
        link = re.search(r'href="([^"]+)"', block)
        if not (date and title and link):
            continue
        day = dt.datetime.strptime(" ".join(date.groups()), "%b %d %Y").date().isoformat()
        text = re.search(r"(?is)<p\b[^>]*>(.*?)</p>", block)
        url = link.group(1)
        out.append({"lab": "anthropic", "title": clean(title.group(1)), "date": day,
                    "url": url if url.startswith("http") else "https://www.anthropic.com" + url,
                    "summary": clean(text.group(1)) if text else ""})
    return out


class Page:
    """A post's text and its own description, fetched once and only when needed."""
    def __init__(self, url):
        self.url, self.raw, self.failed = url, None, False

    def fetch(self):
        if self.raw is None:
            try:
                self.raw = get(self.url).decode("utf-8", "replace")
            except Exception as e:
                self.raw, self.failed = "", True
                print("page failed:", self.url, e)
        return self.raw

    def text(self):
        b = re.sub(r"(?is)<(script|style|noscript|nav|header|footer|svg)\b.*?</\1>", " ", self.fetch())
        b = re.sub(r"(?i)</?(p|h\d|li|div|br|section|td)\b[^>]*>", " . ", b)
        return clean(b)

    def description(self):
        for key in ("og:description", "description", "twitter:description"):
            for tag in re.findall(r"(?is)<meta\b[^>]*>", self.fetch()):
                if re.search(rf'(?:name|property)="{key}"', tag, re.I):
                    c = re.search(r'content="([^"]*)"', tag)
                    if c and len(clean(c.group(1))) >= 40:
                        return clean(c.group(1))
        return ""


def shorten(s, n=260):
    s = re.sub(r"\s*[\u2014\u2013]\s*", ", ", s)
    if len(s) <= n:
        return s
    cut = s[:n]
    end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    return cut[:end + 1] if end > 80 else cut[:cut.rfind(" ")].rstrip(" ,;:") + "\u2026"


def collect():
    jobs = [lambda l=l, u=u: feed_posts(l, u) for l, u in FEEDS] + [anthropic_posts]
    names = [u for _, u in FEEDS] + [ANTHROPIC]
    posts = []
    with cf.ThreadPoolExecutor(8) as ex:
        for name, fut in zip(names, [ex.submit(j) for j in jobs]):
            try:
                got = fut.result()
                posts += got
                if not got:
                    print("nothing in", name)
            except Exception as e:
                print("source failed:", name, e)
    return posts


def discover(posts, catalog, models, state, today, page=Page):
    """Adds new models to [models] (newest first). Returns the names it was not sure about."""
    known = {official.norm(m["name"]) for m in catalog.values()} | {official.norm(m["name"]) for m in models}
    known |= {official.norm(n) for n in official.OLDER}
    ids = {m["id"] for m in models}
    oldest = (today - dt.timedelta(days=MAX_AGE)).isoformat()
    checked, unsure, seen = state.setdefault("posts", {}), [], set()
    for p in sorted(posts, key=lambda p: p["date"]):
        key = p["lab"] + "|" + re.sub(r"\W+", " ", p["title"].lower()).strip()
        if p["date"] < oldest or p["date"] > (today + dt.timedelta(days=1)).isoformat() or key in seen or key in checked:
            continue
        seen.add(key)
        pg = page(p["url"])
        sure, maybe = official.find(p["lab"], p["title"], p["summary"], known, pg.text)
        unsure += [(n, why, p["title"], p["url"]) for n, why in maybe]
        for name, why in sure:
            mid = official.slug(p["lab"], name)
            if mid in ids or mid in catalog:
                continue
            # A site-wide blurb ("The most powerful AI platform...") says nothing about the model.
            about = next((x for x in (pg.description(), p["summary"]) if len(x) >= 40 and
                          (re.search(r"\bmodel\b", x, re.I) or official.norm(name).split()[-1] in official.norm(x).split())), "")
            m = {"id": mid, "name": name, "lab": official.LABS[p["lab"]][0], "announced": p["date"],
                 "description": shorten(about) if about else f"Announced by {official.LABS[p['lab']][0]}.",
                 "links": [{"label": "Announcement", "url": p["url"], "type": "announcement"}]}
            if official.kind_of(name):
                m["type"] = official.kind_of(name)
            models.append(m)
            ids.add(mid)
            known.add(official.norm(name))
            print("NEW", mid, "|", why, "|", p["title"])
        # A page that did not load is tried again next time.
        if not pg.failed:
            checked[key] = p["date"]
    keep = (today - dt.timedelta(days=KEEP_POSTS)).isoformat()
    state["posts"] = {k: d for k, d in checked.items() if d >= keep}
    return unsure


def link_up(catalog, models, manual, alias):
    """Marks announced models that models.dev lists by now and copies their dates to the catalog."""
    maybe = []
    taken = {m.get("listed") for m in models}
    for m in list(models):
        if alias.get(m["id"]) == "":
            models.remove(m)
            continue
        lab = m["id"].split("/")[0]
        hit = alias.get(m["id"]) if alias.get(m["id"]) in catalog else None
        if not hit and not catalog.get(m["id"], {}).get("unreleased"):
            hit = next((k for k, c in sorted(catalog.items()) if not c.get("unreleased")
                        and official.same_model(lab, m["name"], m["announced"], k, c["name"], c["release_date"])), None)
        if hit:
            m["listed"] = hit
            tag(catalog[hit], m["announced"])
            if hit != m["id"]:
                catalog[hit]["announced_id"] = m["id"]
        else:
            m.pop("listed", None)
            if (dt.date.today().toordinal() - official._days(m["announced"])) > 30:
                continue
            maybe += [(m["id"], k) for k, c in catalog.items()
                      if k.split("/")[0] == lab and k not in taken and not c.get("announced")
                      and abs(official._days(c["release_date"]) - official._days(m["announced"])) <= 4
                      and official.norm(m["name"]).split()[0] == official.norm(c["name"]).split()[0]
                      and set(re.findall(official.NUM, official.norm(m["name"]))) == set(re.findall(official.NUM, official.norm(c["name"])))]
    for m in manual:
        lab = m["id"].split("/")[0]
        for k, c in catalog.items():
            if not c.get("unreleased") and official.same_model(lab, m["name"], m["release_date"], k, c["name"], c["release_date"]):
                tag(c, m["release_date"])
                if k != m["id"]:
                    c["announced_id"] = m["id"]
    return maybe


def tag(entry, day):
    if day < entry["release_date"]:
        entry["announced"] = day


def main(cat_path, out_path, state_path, *flags):
    catalog = load(cat_path, None)
    if not isinstance(catalog, dict) or len(catalog) < 50:
        sys.exit("no catalog")
    before = load(out_path, {})
    models = [dict(m) for m in before.get("models", [])]
    state = load(state_path, {})
    old_state = json.dumps(state, sort_keys=True)
    unsure = []
    if "--offline" not in flags:
        try:
            unsure = discover(collect(), catalog, models, state, dt.datetime.now(dt.timezone.utc).date())
        except Exception as e:  # The catalog must still get its dates below.
            print("discovery failed:", repr(e))
            models = [dict(m) for m in before.get("models", [])]
    maybe = link_up(catalog, models, load(os.path.join(HERE, "manual_models.json"), []),
                    load(os.path.join(HERE, "announced_alias.json"), {}))
    models.sort(key=lambda m: (m["announced"], m["id"]), reverse=True)
    if models != before.get("models"):
        now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()
        save(out_path, {"v": 1, "updated": now, "models": models}, separators=(",", ":"))
    if json.dumps(state, sort_keys=True) != old_state:
        save(state_path, state, indent=0, sort_keys=True)
    save(cat_path, dict(sorted(catalog.items())), end="", separators=(",", ":"))
    lines = []
    if unsure:
        lines += ["### Named in official posts but not added", ""] + [f"- **{n}** ({why}): [{t}]({u})" for n, why, t, u in unsure] + [""]
    if maybe:
        lines += ["### May be the same model under another name (announced_alias.json)", ""] + [f"- `{a}` and `{b}`" for a, b in maybe] + [""]
    if lines and os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    print("announced:", len(models), "of which listed:", sum(1 for m in models if m.get("listed")))


if __name__ == "__main__":
    main(*sys.argv[1:])
