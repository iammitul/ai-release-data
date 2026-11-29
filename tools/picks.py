"""Adds or removes one of the developer's picks in picks.json.

Run by the picks workflow, which the phone shortcut starts:
    python3 tools/picks.py <shared text> <news|products|repos|remove> [note]

The shared text can hold more than a link (apps often add a title); the first link wins.
Titles and thumbnails are fetched once here, so the hourly feed job never refetches them.
"""
import sys, os, json, re, time, html, urllib.request, urllib.parse

PICKS = os.path.join(os.path.dirname(__file__), "..", "picks.json")
KEEP_DAYS = 15
UA = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36"
TABS = ("news", "products", "repos")
DROP_PARAMS = re.compile(r"^(utm_.*|si|igsh|igshid|s|t|ref|ref_src|ref_url|feature|fbclid|gclid|share_id|pp)$", re.I)


def clean_url(u):
    """One standard form per link, so a remove always matches the card it should."""
    u = u.strip().rstrip(".,;)")
    p = urllib.parse.urlsplit(u if "://" in u else "https://" + u)
    host = p.netloc.lower().removeprefix("www.").removeprefix("m.").removeprefix("mobile.")
    path = p.path.rstrip("/") or "/"
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query) if not DROP_PARAMS.match(k)]
    if host == "youtu.be":
        return f"https://www.youtube.com/watch?v={path.strip('/')}"
    if host in ("youtube.com", "music.youtube.com"):
        m = re.match(r"^/(shorts|live|embed)/([\w-]+)", path)
        vid = m.group(2) if m else dict(q).get("v")
        if vid:
            return f"https://www.youtube.com/watch?v={vid}"
    if host in ("twitter.com", "x.com", "vxtwitter.com", "fxtwitter.com"):
        m = re.match(r"^/(\w+)/status(?:es)?/(\d+)", path)
        if m:
            return f"https://x.com/{m.group(1)}/status/{m.group(2)}"
    if host in ("instagram.com", "instagr.am"):
        m = re.match(r"^(?:/[\w.]+)?/(p|reel|reels|tv)/([\w-]+)", path)
        if m:
            kind = "reel" if m.group(1).startswith("reel") else m.group(1)
            return f"https://www.instagram.com/{kind}/{m.group(2)}/"
    if host == "github.com":
        parts = path.strip("/").split("/")
        if len(parts) >= 2:
            return f"https://github.com/{parts[0]}/{parts[1]}"
    query = urllib.parse.urlencode(q)
    return urllib.parse.urlunsplit(("https", host, path, query, ""))


def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def page_meta(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html"})
    with urllib.request.urlopen(req, timeout=20) as r:
        page = r.read(400_000).decode("utf-8", "replace")
    def og(name):
        m = re.search(rf'<meta[^>]+(?:property|name)=["\'](?:og:|twitter:)?{name}["\'][^>]+content=["\']([^"\']+)', page, re.I) \
            or re.search(rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\'](?:og:|twitter:)?{name}["\']', page, re.I)
        return html.unescape(m.group(1)).strip() if m else None
    title = og("title")
    if not title:
        m = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
        title = html.unescape(re.sub(r"\s+", " ", m.group(1))).strip() if m else None
    return title, og("description"), og("image")


def meta(url):
    """(title, summary, image) for a link; any part may be None."""
    host = urllib.parse.urlsplit(url).netloc
    try:
        if "youtube.com" in host:
            d = get_json("https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(url, safe=""))
            return d.get("title"), f"Video by {d.get('author_name')}" if d.get("author_name") else None, d.get("thumbnail_url")
        if host == "x.com":
            d = get_json("https://publish.twitter.com/oembed?omit_script=true&url=" + urllib.parse.quote(url, safe=""))
            m = re.search(r"<p[^>]*>(.*?)</p>", d.get("html") or "", re.S)
            words = html.unescape(re.sub(r"<[^>]+>", " ", m.group(1))) if m else ""
            words = re.sub(r"\s+", " ", re.sub(r"https?://t\.co/\w+", "", words)).strip()
            who = d.get("author_name")
            title = (words[:117].rsplit(" ", 1)[0] + "…") if len(words) > 120 else words
            return title or (f"Post by {who}" if who else None), f"Post by {who} on X" if who else None, None
        if "instagram.com" in host:
            return None, None, None  # Instagram blocks this without a Facebook app; the note fills in.
        if host == "github.com":
            owner, repo = urllib.parse.urlsplit(url).path.strip("/").split("/")[:2]
            d = get_json(f"https://api.github.com/repos/{owner}/{repo}")
            return d.get("full_name"), d.get("description"), (d.get("owner") or {}).get("avatar_url")
        return page_meta(url)
    except Exception as ex:
        print("could not read details:", type(ex).__name__, ex)
        return None, None, None


def fallback_title(url):
    host = urllib.parse.urlsplit(url).netloc
    if "instagram.com" in host:
        return "Reel on Instagram" if "/reel/" in url else "Post on Instagram"
    if host == "x.com":
        return "Post on X"
    if "youtube.com" in host:
        return "Video on YouTube"
    return host


def main():
    shared, action = sys.argv[1], sys.argv[2].strip().lower()
    note = (sys.argv[3] if len(sys.argv) > 3 else "").strip()
    m = re.search(r"https?://\S+", shared) or re.search(r"\b[\w-]+(\.[\w-]+)+/\S*", shared)
    if not m:
        sys.exit("No link found in the shared text.")
    url = clean_url(m.group(0))
    try:
        picks = json.load(open(PICKS))
    except Exception:
        picks = []
    now = int(time.time())
    picks = [p for p in picks if now - p["added"] < KEEP_DAYS * 86400 and clean_url(p["url"]) != url]
    if action == "remove":
        print("Removed", url)
    elif action in TABS:
        title, summary, image = meta(url)
        if "instagram.com" in url and note:
            title, note_used = note, True
        else:
            note_used = False
        pick = {"url": url, "tab": action, "added": now, "title": (title or fallback_title(url))[:200]}
        body = note if note and not note_used else summary
        if body:
            pick["summary"] = body[:280]
        if image:
            pick["image"] = image
        picks.insert(0, pick)
        print("Added to", action, json.dumps(pick, ensure_ascii=False))
    else:
        sys.exit(f"Unknown choice: {action}")
    with open(PICKS, "w") as f:
        f.write(json.dumps(picks, indent=1, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
