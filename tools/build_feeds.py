"""Builds the sample news, products, repos and prices lists.

Usage: python3 tools/build_feeds.py tools/sources.json <previous output dir> <output dir>

Each run merges what the sources publish now with the previous output, so items
stay available for a few days after they drop out of a source's own feed.
Only titles, a short trimmed summary and links are kept. The full article stays
on the publisher's site.
"""
import sys, os, json, re, time, html, hashlib, calendar, urllib.request, urllib.parse
import concurrent.futures as cf
import feedparser

SOURCES, PREV, OUT = sys.argv[1:4]
NOW = int(time.time())
DAY = 86400
UA = "Mozilla/5.0 (compatible; feed-fetcher/1.0)"
BROWSER_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
TOKEN = os.environ.get("GH_TOKEN", "")
KEEP_DAYS = {"news": 5, "products": 15, "repos": 15}
# Lab blogs post rarely, so they keep a longer window (and a few posts each) instead of vanishing after a week.
LAB_DAYS, LAB_MAX = 15, 6
LAB_MIN, LAB_FLOOR_DAYS = 2, 60   # a quiet lab still shows its latest 2 posts from the last 60 days
LATE_SECS = 3 * 3600             # a card that reaches us later than this sits at its publish time
PER_DAY = 3                       # cards a day per source by default ("Normal"); a source can set perDay
MAX_PER_DAY = 10                  # the most any reader can choose ("More"); kept in the .v2 files
HN_WINDOW = 4 * 3600              # Hacker News: rank by points gained over this window
# Big names and topics; The Decoder has no popularity signal, so relevance stands in for "top".
BIG_RE = re.compile(r"\b(openai|anthropic|claude|google|gemini|deepmind|meta|llama|nvidia|microsoft|apple|xai|grok|"
                    r"mistral|deepseek|qwen|alibaba|amazon|gpt-?\d[\w.]*|o\d|chatgpt|sora|copilot|"
                    r"regulat\w*|ai act|lawsuit|court|ban\w*|funding|raises?|acquir\w*|ipo|"
                    r"launch\w*|releas\w*|model|benchmark\w*|agents?|chips?|safety)\b", re.I)
STATE = {}                        # set by main(); per-run memory such as Hacker News points


def is_lab(src):
    return src.get("group") in ("AI labs", "From the labs")
CAP = {"news": 600, "products": 400, "repos": 300}
SUMMARY_LEN = 280
GH_CALLS = 450          # GitHub API budget per run (the Actions token allows 1,000 an hour)
REPO_MIN_STARS = 20
STATE_VERSION = 2       # bump to rebuild repo history from scratch
RULES_VERSION = 3       # bump when News/Products filters change, so kept items are sorted again

# Lab blogs mix product news with research and stories. Products keeps posts that are
# tagged as products or announce something; News gets the rest.
# Clear launches always count as product updates.
STRONG_LAUNCH_RE = re.compile(
    r"\b(introduc\w*|launch\w*|now available|available (?:now|today|in|on|to|for)|rolling out|rolls out|"
    r"general availability|unveil\w*|debut\w*|is here|are here|coming to|arrives?|now in beta|is now|are now|"
    r"can now|now (?:lets|supports?|works|has|with))\b"
    # Feature posts often start with an instruction: "Turn artifacts into apps".
    r"|^(turn|create|make|connect|share|say hello to|bring)\b", re.I)
# Company news (money, deals, people, policy) goes to News even when it "announces" something.
COMPANY_RE = re.compile(
    r"\b(ipo|initial public offering|funding|raises|series [a-f]|acquires|acquisition|appoints|hires|earnings|"
    r"lawsuit|testimony|letter|policy|board|valuation)\b", re.I)
# Stories, guides, interviews and customer case studies go to News.
STORY_RE = re.compile(
    r"(^(how|why|what|when|where|who|inside|behind|lessons|a look)\b)|\b(helps?|uses?|used|using|partners? with|"
    r"customers?|case study|guide|interview|podcast|webinar|on ai\b|explains?|ways to|tips|story|stories|"
    r"perspective|reflections?|q&a)\b", re.I)
WEAK_LAUNCH_RE = re.compile(
    r"\b(releas\w*|announc\w*|new|update[sd]?|ships?|shipping|brings?|adds?|gets|expand\w*|beta|preview|"
    r"pricing|upgrade\w*|features?|try|meet)\b", re.I)
PRODUCT_TAGS = {"product", "products", "product updates", "release notes", "gemini app", "gemini models", "gemini",
                "developer tools", "google labs", "chatgpt", "codex", "api", "claude", "announcements",
                "copilot", "github copilot", "changelog", "search", "android", "chrome", "maps", "google workspace",
                "pixel", "workspace"}
NOT_PRODUCT_TAGS = {"science", "research", "webinars", "startup", "guides", "demos", "engineering",
                    "global affairs", "safety", "ai adoption", "openai on openai", "publication",
                    "intelligence age", "arts & culture", "policy", "learning", "education", "customer stories",
                    "company announcements (deprecated)"}


def is_product(title, tags):
    tags = {t.lower().strip() for t in tags}
    if COMPANY_RE.search(title):
        return False
    if STRONG_LAUNCH_RE.search(title):
        return True
    if STORY_RE.search(title) or tags & NOT_PRODUCT_TAGS:
        return False
    return bool(WEAK_LAUNCH_RE.search(title) or tags & PRODUCT_TAGS)

AI_WORDS = (r"ai|a\.i\.|llms?|gpts?|gpt-\w+|agents?|agentic|machine learning|deep learning|ml|"
            r"neural|claude|gemini|chatgpt|openai|anthropic|mcp|model context protocol|rag|"
            r"diffusion|copilot|inference|transformers?|chatbots?|embeddings?|genai|generative|"
            r"ollama|llama|mistral|qwen|deepseek|whisper|fine-?tun\w*|lora|vlm|multimodal|"
            r"language models?|text-to-\w+|speech-to-text|tts|vllm|langchain|pytorch|hugging ?face|"
            r"reasoning models?|vector database|prompt\w*|"
            r"nvidia|gpus?|tpus?|chips?|semiconductors?|data ?cent(?:er|re)s?|robots?|robotics|humanoids?|"
            r"superintelligence|agi|frontier models?|foundation models?|open-weights?|benchmarks?")
AI_RE = re.compile(r"\b(" + AI_WORDS + r")\b", re.I)
# A bare package release such as "sqlite-utils 4.2.2" or "datasette-charts-pie 0.1a0".
RELEASE_NOTE_RE = re.compile(r"^[\w.-]+ v?\d+(?:\.\d+)+[\w.-]*$")
AI_TOPICS = {"ai", "llm", "llms", "machine-learning", "deep-learning", "artificial-intelligence",
             "generative-ai", "genai", "agents", "ai-agents", "agent", "mcp", "rag", "chatgpt",
             "openai", "claude", "gemini", "llama", "diffusion", "stable-diffusion", "nlp",
             "transformers", "pytorch", "computer-vision", "inference", "vllm", "langchain",
             "ollama", "embeddings", "vector-database", "multimodal", "speech-recognition", "tts"}

TAG = re.compile(r"<[^>]+>")
JUNK = re.compile(r"\s*(Discussion\s*\|\s*Link|The post .{0,200} appeared first on .{0,80}\.?|Read more|Continue reading.*)\s*$", re.I)
IMG = re.compile(r"<img[^>]+src=[\"'](https?://[^\"']+)[\"']", re.I)
GH = re.compile(r"https?://(?:www\.)?github\.com/([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/([A-Za-z0-9._-]{1,100})")
GH_RESERVED = {"features", "topics", "sponsors", "marketplace", "apps", "settings", "login", "about",
               "pricing", "enterprise", "collections", "trending", "orgs", "users", "blog", "site",
               "security", "customer-stories", "readme", "events", "explore", "notifications",
               "new", "organizations", "contact", "resources", "solutions", "team", "github-copilot",
               "copilot", "codespaces", "advisories", "search", "pulls", "issues", "join", "signup"}

report = []


def log(*a):
    print(*a, flush=True)


def get(url, accept="*/*", headers=None):
    h = {"User-Agent": UA, "Accept": accept}
    h.update(headers or {})
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=30) as r:
        return r.read()


def load(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def save(name, data):
    with open(os.path.join(OUT, name), "w") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))


def text(s):
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", s or "")
    s = TAG.sub(" ", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def trim(s, n=SUMMARY_LEN):
    if len(s) <= n:
        return s
    return s[:n].rsplit(" ", 1)[0].rstrip(",;:-(") + "…"


def canon(u):
    p = urllib.parse.urlsplit(u.strip())
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True)
         if not k.lower().startswith(("utm_", "ref", "fbclid", "gclid", "mc_", "source"))]
    return urllib.parse.urlunsplit(((p.scheme or "https").lower(), p.netloc.lower(), p.path,
                                    urllib.parse.urlencode(q), ""))


def title_key(title):
    t = (title or "").lower().translate(str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"'}))
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def item_id(url):
    return hashlib.sha1(canon(url).encode()).hexdigest()[:16]


def when(e):
    for k in ("published_parsed", "updated_parsed", "created_parsed"):
        t = e.get(k)
        if t:
            return min(calendar.timegm(t), NOW)
    return None


def good_image(u):
    if not u or not u.startswith("http"):
        return False
    low = u.lower()
    return not any(x in low for x in ("pixel", "1x1", "feedburner", "gravatar", "emoji", ".svg"))


def image(e):
    for k in ("media_content", "media_thumbnail"):
        for m in e.get(k) or []:
            u = m.get("url")
            if good_image(u) and m.get("medium") in (None, "image"):
                return u
    for l in e.get("links") or []:
        if l.get("rel") == "enclosure" and (l.get("type") or "").startswith("image") and good_image(l.get("href")):
            return l.get("href")
    for blob in [e.get("summary") or ""] + [c.get("value") or "" for c in e.get("content") or []]:
        m = IMG.search(blob)
        if m and good_image(m.group(1)):
            return m.group(1)
    return None


# ---------------------------------------------------------------- preview images

OG_RE = [re.compile(p, re.I) for p in (
    r'<meta[^>]+(?:property|name)=["\']og:image(?::secure_url|:url)?["\'][^>]*content=["\']([^"\']+)',
    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]*(?:property|name)=["\']og:image(?::secure_url|:url)?["\']',
    r'<meta[^>]+(?:property|name)=["\']twitter:image(?::src)?["\'][^>]*content=["\']([^"\']+)',
    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]*(?:property|name)=["\']twitter:image(?::src)?["\']',
    r'<link[^>]+rel=["\']image_src["\'][^>]*href=["\']([^"\']+)',
)]
OG_TRIES = 3            # a page that failed to load is tried again on the next runs, then given up
OG_PER_RUN = 500        # at most this many pages are read per run; the rest wait for the next hour
OG_KEEP_DAYS = 30


# Sites that refuse every automated read; asking them each hour only wastes time.
NO_PREVIEW_HOSTS = ("producthunt.com",)


DESC_RE = [re.compile(p, re.I) for p in (
    r'<meta[^>]+(?:property|name)=["\']og:description["\'][^>]*content=["\']([^"\']+)',
    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]*(?:property|name)=["\']og:description["\']',
    r'<meta[^>]+name=["\']description["\'][^>]*content=["\']([^"\']+)',
    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]*name=["\']description["\']',
)]


def blocked_host(url):
    host = urllib.parse.urlsplit(url).netloc.lower()
    return any(host == h or host.endswith("." + h) for h in NO_PREVIEW_HOSTS)


# A site's stock line, the same on every page ("A Blog post by NVIDIA on Hugging Face").
GENERIC_DESC_RE = re.compile(r"^an? (blog )?post by .{1,80} on hugging face\.?$|^we.re on a journey to advance and democratize"
                             r"|^contribute to \S+ development by creating an account on github", re.I)


def norm_desc(d):
    return re.sub(r"\s+", " ", (d or "").lower()).strip(" .…")


def generic_descriptions(items, cache):
    """Descriptions that three or more cards from one site share are the site's tagline, not the story's."""
    count = {}
    for it in items:
        d = norm_desc((cache.get(it["id"]) or {}).get("d"))
        if d:
            key = (urllib.parse.urlsplit(it.get("url") or "").netloc.lower(), d)
            count[key] = count.get(key, 0) + 1
    return {k for k, n in count.items() if n >= 3}


def fill_summary(it, c, generic):
    """A card that arrived with no summary (1.16): the maker's own post text on Hacker News,
    else the page's description, unless that only repeats the title or is the site's stock line."""
    title = it["title"].lower()
    github = urllib.parse.urlsplit(it.get("url") or "").netloc.lower() == "github.com"
    for d in (c.get("hx"), c.get("d")):
        d = JUNK.sub("", text(d or "")).strip()
        if github:          # GitHub adds " - owner/repo" to the repo's own description
            d = re.sub(r"\s+-\s+[\w.-]+/[\w.-]+$", "", d)
        nd = norm_desc(d)
        if not nd or nd in title or len(nd) < 12 or GENERIC_DESC_RE.search(d):
            continue
        if (urllib.parse.urlsplit(it.get("url") or "").netloc.lower(), nd) in generic:
            continue
        return trim(d)
    return ""


HN_ITEM = "https://hacker-news.firebaseio.com/v0/item/{}.json"
HN_PER_RUN = 300


def hn_texts(items, cache):
    """Show HN, Launch HN and similar posts: the text the maker wrote on Hacker News, read once per post."""
    todo = [i for i in items if i.get("_hnid") and "hx" not in (cache.get(i["id"]) or {})
            and (cache.get(i["id"]) or {}).get("hn", 0) < OG_TRIES][:HN_PER_RUN]
    if not todo:
        return

    def one(it):
        try:
            return it, json.loads(get(HN_ITEM.format(it["_hnid"]), accept="application/json") or b"null"), None
        except Exception as e:
            return it, None, f"{type(e).__name__}: {str(e)[:80]}"

    got = failed = 0
    with cf.ThreadPoolExecutor(16) as pool:
        for it, post, err in pool.map(one, todo):
            c = dict(cache.get(it["id"]) or {})
            c["t"] = NOW
            if err:
                c["hn"] = c.get("hn", 0) + 1
                failed += 1
            else:
                c.pop("hn", None)
                c["hx"] = text((post or {}).get("text") or "")
                got += bool(c["hx"])
            cache[it["id"]] = c
    log(f"Hacker News: maker text for {got} of {len(todo)} posts, {failed} failed")


def page_image(url):
    return page_meta(url)[0]


def page_meta(url):
    """The preview image and description a page gives to link previews (og:image, og:description).
    Either is "" when the page has none. Raises on a network error so the page can be tried again."""
    if blocked_host(url):
        return "", ""
    req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA, "Accept": "text/html,*/*;q=0.5",
                                               "Accept-Language": "en"})
    with urllib.request.urlopen(req, timeout=12) as r:
        if "html" not in (r.headers.get("Content-Type") or "html").lower():
            return "", ""      # a PDF or a file: nothing to show
        head = r.read(400_000).decode("utf-8", "replace")
        base = r.geturl()
    head = head.split("</head>", 1)[0] if "</head>" in head else head
    image = ""
    for rx in OG_RE:
        m = rx.search(head)
        if m:
            u = urllib.parse.urljoin(base, html.unescape(m.group(1).strip()))
            if u.startswith("http://"):
                u = "https://" + u[7:]
            if good_image(u):
                image = u
                break
    desc = ""
    for rx in DESC_RE:
        m = rx.search(head)
        if m:
            desc = text(m.group(1))
            break
    return image, desc


def add_previews(items, sources):
    """Gives cards without a picture the page's own preview image, and cards from sources whose
    feed summary is junk (an image's alt text, a category name) the page's own description.
    Each page is read once; Product Hunt, which blocks page reads, goes through its API."""
    cache = STATE.setdefault("og", {})
    page_desc = {s["id"] for s in sources if s.get("page_summary")}
    ph_thumbs(items, cache)
    ph_by_slug(items, cache)
    ph_by_name(items, cache)
    hn_texts(items, cache)

    def wanted(i):
        if blocked_host(i.get("url") or ""):
            return False
        c = cache.get(i["id"])
        if c is not None and c.get("n", 0) >= OG_TRIES and (c.get("u") is None or "d" not in c):
            return False
        # A card with no summary gets the page's description too (1.16), so read its page once.
        want_desc = i["src"] in page_desc or not i.get("summary")
        if c is None or c.get("u") is None:
            return not i.get("image") or want_desc
        return want_desc and "d" not in c

    todo = [i for i in items if i.get("url") and wanted(i)][:OG_PER_RUN]

    errors = []

    def one(it):
        try:
            u, d = page_meta(it["url"])
            return it, u, d, None
        except Exception as e:
            err = f"{type(e).__name__}: {str(e)[:80]}"
            if len(errors) < 6:
                errors.append(f"{urllib.parse.urlsplit(it['url']).netloc} {err}")
            return it, None, None, err

    found = failed = 0
    if todo:
        with cf.ThreadPoolExecutor(16) as pool:
            for it, u, d, err in pool.map(one, todo):
                c = dict(cache.get(it["id"]) or {})   # keeps what other lookups saved (Hacker News text)
                if err:
                    c.update(u=c.get("u") or None, n=c.get("n", 0) + 1, t=NOW)
                    failed += 1
                else:
                    c.pop("n", None)
                    c.update(u=c.get("u") or u, d=d, t=NOW)
                    found += bool(u)
                cache[it["id"]] = c
    generic = generic_descriptions(items, cache)
    for it in items:
        c = cache.get(it["id"]) or {}
        if not it.get("image") and c.get("u"):
            it["image"] = c["u"]
        if it["src"] in page_desc and "d" in c:
            d = c["d"]
            # The page's own description replaces the feed's; none is better than alt text.
            it["summary"] = "" if not d or d.lower().rstrip("…. ").strip() in it["title"].lower() else trim(JUNK.sub("", d))
        if c.get("pd"):
            # Product Hunt: the maker's description says more than the one-line tagline.
            it["summary"] = trim(c["pd"])
        if not it.get("summary"):
            it["summary"] = fill_summary(it, c, generic)
        it.pop("_page", None)
        it.pop("_phid", None)
        it.pop("_hnid", None)
    for e in errors:
        log("  preview error:", e)
    STATE.setdefault("og_stats", []).append({"read": len(todo), "found": found, "failed": failed})
    log(f"preview images: read {len(todo)} pages, found {found}, failed {failed}")


PH_TOKEN = os.environ.get("PH_TOKEN", "")
PH_BATCH = 20


def ph_wanted(it, cache):
    """A launch still needs the API when we have no description from it yet (1.16), or no picture
    and no answer. A launch the API didn't answer for is tried again on later runs, then left."""
    c = cache.get(it["id"]) or {}
    if c.get("pn", 0) >= OG_TRIES:
        return False
    return "pd" not in c or (not it.get("image") and not c.get("u") and not c.get("ph"))


def ph_save(it, cache, post, how):
    c = dict(cache.get(it["id"]) or {})
    c.pop("pn", None)
    c.update(u=c.get("u") or ph_picture(post), pd=ph_description(post), ph=c.get("ph") or how, t=NOW)
    cache[it["id"]] = c
    return bool(c["u"])


def ph_missed(it, cache):
    c = dict(cache.get(it["id"]) or {})
    c.update(pn=c.get("pn", 0) + 1, t=NOW)
    cache[it["id"]] = c


def ph_thumbs(items, cache):
    """Product Hunt: the launch's description and first gallery image (or its thumbnail) from the official API."""
    todo = [i for i in items if i.get("_phid") and ph_wanted(i, cache)]
    if not todo or not PH_TOKEN:
        if todo:
            log("Product Hunt: no PH_TOKEN, skipping", len(todo), "launches")
        return
    got = missed = 0
    for k in range(0, len(todo), PH_BATCH):
        batch = todo[k:k + PH_BATCH]
        q = "query {" + " ".join(f'p{n}: post(id: "{it["_phid"]}") {{ description thumbnail {{ url }} media {{ type url }} }}'
                                 for n, it in enumerate(batch)) + "}"
        try:
            data = ph_query(q)
        except Exception as e:
            log("Product Hunt API error:", type(e).__name__, str(e)[:120])
            return
        for n, it in enumerate(batch):
            post = data.get(f"p{n}")
            # No answer for a launch (rate limit, an error) is not the same as a launch with no pictures.
            if post is None:
                ph_missed(it, cache)
                missed += 1
                continue
            got += ph_save(it, cache, post, 1)
    log(f"Product Hunt: {got} pictures for {len(todo)} launches, {missed} not answered")


def ph_query(q):
    req = urllib.request.Request("https://api.producthunt.com/v2/api/graphql",
                                 data=json.dumps({"query": q}).encode(),
                                 headers={"Authorization": f"Bearer {PH_TOKEN}", "Content-Type": "application/json",
                                          "Accept": "application/json", "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        body = json.load(r)
    if body.get("errors"):
        log("  Product Hunt API says:", str(body["errors"])[:160])
    if not body.get("data"):
        raise RuntimeError("no data in the answer")
    return body["data"]


def ph_description(post):
    """The maker's description. Kept only when it says more than the one-line tagline."""
    d = text(post.get("description") or "")
    return d if len(d) >= 20 else ""


def ph_picture(post):
    media = [m["url"] for m in post.get("media") or [] if m.get("type") == "image" and good_image(m.get("url"))]
    thumb = (post.get("thumbnail") or {}).get("url")
    u = media[0] if media else (thumb if good_image(thumb) else "")
    if u and "imgix.net" in u:
        u = u.split("?")[0] + "?auto=format&fit=max&w=800"
    return u


def ph_by_slug(items, cache):
    """Cards kept from earlier runs have no launch id, but their link has the product's name in
    it, which is usually also the launch's. One batched lookup per 20 cards; misses go by name."""
    todo = [i for i in items if i["src"].startswith("producthunt") and not i.get("_phid")
            and ph_wanted(i, cache) and not (cache.get(i["id"]) or {}).get("ps")]
    todo = [i for i in todo if re.search(r"producthunt\.com/(?:products|posts)/[\w-]+", i.get("url") or "")]
    if not todo or not PH_TOKEN:
        return
    got = found = 0
    for k in range(0, len(todo), PH_BATCH):
        batch = todo[k:k + PH_BATCH]
        slugs = [re.search(r"producthunt\.com/(?:products|posts)/([\w-]+)", i["url"]).group(1) for i in batch]
        q = "query {" + " ".join(f'p{n}: post(slug: "{sl}") {{ name description thumbnail {{ url }} media {{ type url }} }}'
                                 for n, sl in enumerate(slugs)) + "}"
        try:
            data = ph_query(q)
        except Exception as e:
            log("Product Hunt API error:", type(e).__name__, str(e)[:120])
            return
        for n, it in enumerate(batch):
            post = data.get(f"p{n}")
            names = {title_key(it["title"]), re.sub(r" by [a-z0-9 ]+$", "", title_key(it["title"]))}
            if post and title_key(post.get("name")) in names:
                found += 1
                got += ph_save(it, cache, post, 3)
            else:
                c = dict(cache.get(it["id"]) or {})
                c.update(ps=1, t=NOW)
                cache[it["id"]] = c
    log(f"Product Hunt by link: {found} of {len(todo)} older cards found, {got} with pictures")


def ph_by_name(items, cache):
    """Cards kept from earlier runs have no launch id; match them to recent launches by name."""
    todo = [i for i in items if i["src"].startswith("producthunt") and not i.get("_phid")
            and ph_wanted(i, cache)]
    if not todo or not PH_TOKEN:
        return
    # The feed sometimes adds the maker ("Nano Banana 3 by Gemini"); the API name doesn't.
    want = {}
    for i in todo:
        k = title_key(i["title"])
        want[k] = i
        want.setdefault(re.sub(r" by [a-z0-9 ]+$", "", k), i)
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW - KEEP_DAYS["products"] * DAY - DAY))
    after, pages, got = None, 0, 0
    try:
        while want and pages < 20:
            cursor = f', after: "{after}"' if after else ""
            data = ph_query('query { posts(featured: true, order: NEWEST, first: 50, postedAfter: "%s"%s) { pageInfo { endCursor hasNextPage } '
                            'edges { node { name description thumbnail { url } media { type url } } } } }' % (since, cursor))
            posts = data.get("posts") or {}
            edges = posts.get("edges") or []
            if pages == 0 and edges:
                log("  Product Hunt sample:", [e["node"].get("name") for e in edges[:3]], "want e.g.", list(want)[:3])
            for edge in edges:
                node = edge.get("node") or {}
                it = want.pop(title_key(node.get("name")), None)
                if it is not None:
                    got += ph_save(it, cache, node, 2)
            pages += 1
            info = posts.get("pageInfo") or {}
            if not info.get("hasNextPage"):
                break
            after = info.get("endCursor")
    except Exception as e:
        log("Product Hunt API error:", type(e).__name__, str(e)[:120])
    searched_all = pages and not (posts.get("pageInfo") or {}).get("hasNextPage", True)
    if pages:
        for it in {id(i): i for i in want.values()}.values():
            c = dict(cache.get(it["id"]) or {})
            if "pd" in c:
                continue
            c["pq"] = c.get("pq", 0) + 1
            # Searched every recent launch, or a few runs of 20 pages found nothing: give up on these.
            if searched_all or c["pq"] >= OG_TRIES:
                c.update(u=c.get("u") or "", pd="", ph=c.get("ph") or 2)
            c["t"] = NOW
            cache[it["id"]] = c
    log(f"Product Hunt by name: {got} pictures for {len(todo)} older cards ({pages} pages)")


def prune_previews():
    cache = STATE.get("og", {})
    for k in [k for k, v in cache.items() if v.get("t", 0) < NOW - OG_KEEP_DAYS * DAY]:
        del cache[k]
    STATE.pop("og_stats", None)


# ---------------------------------------------------------------- fetching

JSON_KINDS = ("hf_papers", "hf_models", "hf_spaces")
# Spaces: skip copies of other demos and anything for faking or undressing people.
SPACE_SKIP_RE = re.compile(r"revamp|duplicate|clone|copy|-v\d+$|face-?swap|deepfake|nsfw|nude|undress|porn|hentai|eros|erotic|lewd|spicy|uncensored|18\+", re.I)
# Copies of someone else's model (quantized, uncensored, converted) are not news of their own.
REUPLOAD_RE = re.compile(r"gguf|uncensored|abliterated|\bawq\b|gptq|\bmlx\b|exl[23]|\bfp8\b|\bint[48]\b|\b[48]-?bit\b|"
                         r"quant|\bbnb\b|gsq|onnx|heretic", re.I)


def fetch_source(src):
    """Returns (entries, used_url, error). Entries are feedparser entries or dicts for APIs."""
    if src.get("kind") == "picks":
        return [], None, None
    urls = src["url"] if isinstance(src["url"], list) else [src["url"]]
    err = None
    attempts = [(u, ua) for u in urls for ua in (None, BROWSER_UA)]
    for u, ua in attempts:
        try:
            raw = get(u, accept="application/json" if src.get("kind") in JSON_KINDS
                      else "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
                      headers={"User-Agent": ua} if ua else None)
            if src.get("kind") in JSON_KINDS:
                return json.loads(raw), u, None
            parsed = feedparser.parse(raw)
            if not parsed.entries:
                err = "no entries" + (f" ({parsed.bozo_exception})" if parsed.bozo else "")
                continue
            return parsed.entries, u, None
        except Exception as ex:
            err = f"{type(ex).__name__}: {ex}"[:160]
    return [], None, err


# ---------------------------------------------------------------- manual entries

PICKS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "picks.json")
PICK_DAYS = 15


def pick_items(tab, sources, prev_seen):
    """Cards for manual entries. They skip every filter, window and daily cap."""
    src = next((s for s in sources if s.get("kind") == "picks"), None)
    if not src:
        return []
    out = []
    for p in load(PICKS_FILE, []):
        if p.get("tab") != tab or NOW - p.get("added", 0) > PICK_DAYS * DAY:
            continue
        pid = item_id(p["url"])
        it = {"id": pid, "src": src["id"], "title": p["title"], "summary": p.get("summary"),
              "url": p["url"], "image": p.get("image"), "ts": p["added"],
              "seen": prev_seen.get(pid) or p["added"]}
        out.append({k: v for k, v in it.items() if v not in (None, "", [])})
    return out


# ---------------------------------------------------------------- news and products

def paper_entries(src, raw):
    """Hugging Face daily papers JSON -> feed-like entries; keeps each day's most upvoted few."""
    out, per_day = [], {}
    for x in raw if isinstance(raw, list) else []:
        p = x.get("paper") or {}
        pid, votes = p.get("id"), p.get("upvotes") or 0
        if not pid:
            continue
        stamp = x.get("publishedAt") or p.get("publishedAt")
        per_day.setdefault((stamp or "")[:10], []).append((votes, x, p, pid, stamp))
    for day in per_day.values():
      good = [t for t in day if t[0] >= src.get("min_upvotes", 0)]
      for votes, x, p, pid, stamp in sorted(good, key=lambda t: -t[0])[:src.get("top", 5)]:
          try:
              ts = time.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S") if stamp else None
          except ValueError:
              ts = None
          out.append({"link": f"https://huggingface.co/papers/{pid}", "title": x.get("title") or p.get("title"),
                      "summary": p.get("ai_summary") or p.get("summary") or "", "published_parsed": ts,
                      "media_thumbnail": [{"url": x["thumbnail"]}] if x.get("thumbnail") else []})
    return out


def items_from(src, entries):
    if src.get("kind") == "hf_papers":
        entries = paper_entries(src, entries)
    out = []
    for e in entries[:src.get("max", 40)]:
        link, title = e.get("link"), text(e.get("title"))
        if not link or not title:
            continue
        raw_summary = text(e.get("summary") or "")
        points = None
        if src.get("rank") == "hn":
            m = re.search(r"Points:\s*(\d+)", raw_summary)
            points = int(m.group(1)) if m else None
        summary = "" if src.get("nosummary") else trim(JUNK.sub("", raw_summary))
        if summary and summary.lower().rstrip("…").strip() in title.lower():
            summary = ""
        if src.get("filter") == "ai" and not AI_RE.search(f"{title} {summary}"):
            continue
        if src.get("skip_releases") and RELEASE_NOTE_RE.match(title):
            continue
        if src.get("filter") in ("product", "notproduct"):
            tags = [t.get("term") or "" for t in e.get("tags") or []]
            if is_product(title, tags) != (src["filter"] == "product"):
                continue
        it = {"id": item_id(link), "src": src["id"], "title": title, "summary": summary,
              "url": link, "image": image(e), "ts": when(e)}
        # Product Hunt blocks reading its pages, but its feed links to the product's own site
        # through a short redirect; that site's preview image is used instead.
        m = re.search(r"Post/(\d+)", e.get("id") or "") if "producthunt.com" in json.dumps(src.get("url")) else None
        if m:
            it["_phid"] = m.group(1)
        if "hnrss.org" in json.dumps(src.get("url")):
            h = re.search(r"news\.ycombinator\.com/item\?id=(\d+)", e.get("comments") or e.get("id") or "")
            if h:
                it["_hnid"] = h.group(1)
        if points is not None:
            it["pts"] = points
        out.append(it)
    return out


def hn_score(it):
    """Points gained over the last HN_WINDOW, plus a little of the total so a big story that
    has slowed down still counts. Keeps a short points history in STATE between runs."""
    pts = it.get("pts")
    if pts is None:
        return 0.0
    hist = STATE.setdefault("hn", {}).setdefault(it["id"], [])
    if not hist or hist[-1][1] != pts:
        hist.append([NOW, pts])
    del hist[:-48]
    age = NOW - (it["ts"] or NOW)
    if age <= HN_WINDOW:
        gained = pts                      # a young post earned all of it recently
    else:
        before = [p for t, p in hist if t <= NOW - HN_WINDOW]
        if before:
            gained = pts - before[-1]
        else:                             # no reading that old: estimate from its average pace
            gained = pts * HN_WINDOW / max(age, HN_WINDOW)
    return gained + 0.1 * pts


def relevance(it):
    return len(set(m.lower() for m in BIG_RE.findall(f"{it['title']} {it.get('summary') or ''}")))


def day_ranks(items, by_id, prev_dr):
    """Gives each card its rank within its source's day ("dr"), keeping ranks already given:
    a card readers have seen keeps its place, and newcomers fill the next free ranks in order
    of the source's signal (HN points gained, relevance, or arrival). Drops ranks past MAX_PER_DAY."""
    groups = {}
    for it in items:
        day = time.strftime("%Y-%m-%d", time.gmtime(it["ts"]))
        groups.setdefault((it["src"], day), []).append(it)
    out = []
    for (sid, _), group in groups.items():
        kind = (by_id.get(sid) or {}).get("rank")
        if kind == "hn":
            key = lambda i: -hn_score(i)
        elif kind == "relevance":
            key = lambda i: (-relevance(i), -(i["ts"] or 0))
        else:
            key = lambda i: (i.get("seen") or i["ts"] or 0, i["ts"] or 0)
        taken = set()
        for it in group:
            r = prev_dr.get(it["id"])
            if r and r not in taken:
                it["dr"] = r
                taken.add(r)
            else:
                it.pop("dr", None)
        free = (r for r in range(1, 1000) if r not in taken)
        for it in sorted((i for i in group if "dr" not in i), key=key):
            it["dr"] = next(free)
        for it in group:
            if it["dr"] <= MAX_PER_DAY:
                it.pop("pts", None)
                out.append(it)
    return sorted(out, key=lambda i: i["ts"], reverse=True)


def build_tab(tab, sources, fetched):
    prev_file = load(os.path.join(PREV, f"{tab}.v2.json"), None) or load(os.path.join(PREV, f"{tab}.json"), {})
    # When the sorting rules change, rebuild from the sources instead of keeping old items,
    # but remember when each item was first seen so nothing looks new again.
    seen_before = {}
    for other in ("news", "products"):
        for i in (load(os.path.join(PREV, f"{other}.v2.json"), None) or load(os.path.join(PREV, f"{other}.json"), {})).get("items", []):
            seen_before.setdefault(i["id"], i.get("seen"))
    prev = {i["id"]: i for i in prev_file.get("items", [])} if prev_file.get("rules") == RULES_VERSION else {}
    merged, base_cutoff = {}, NOW - KEEP_DAYS[tab] * DAY
    for src in sources:
        entries = fetched[src["id"]][0]
        kept = 0
        lab = is_lab(src)
        cutoff = NOW - LAB_DAYS * DAY if lab else base_cutoff
        for it in items_from(src, entries):
            if it["id"] in merged:
                continue
            old = prev.get(it["id"])
            it["seen"] = old["seen"] if old else (seen_before.get(it["id"]) or NOW)
            if it["ts"] is None:
                it["ts"] = it["seen"]
            # A lab post older than the normal window is a backfill, not news: file it by its own date.
            if lab and not old and it["ts"] < base_cutoff:
                it["seen"] = min(it["seen"], it["ts"])
            if lab and kept >= LAB_MAX and it["ts"] < base_cutoff:
                continue
            if it["ts"] >= cutoff or (lab and kept < LAB_MIN and it["ts"] >= NOW - LAB_FLOOR_DAYS * DAY):
                merged[it["id"]] = it
                kept += 1
        fetched[src["id"]][3]["kept"] = kept
    by_id = {s["id"]: s for s in sources}
    for pid, it in prev.items():
        src = by_id.get(it["src"])
        # Paper picks are rebuilt from the source each run, so a dropped pick stays dropped.
        if src is not None and src.get("kind") == "hf_papers" and pid not in merged:
            continue
        if pid in merged or src is None or it["ts"] < (NOW - LAB_DAYS * DAY if is_lab(src) else base_cutoff):
            continue
        # Older items get the same cleanup and filters as fresh ones, so rule changes apply to them too.
        if it.get("summary"):
            it["summary"] = JUNK.sub("", it["summary"]).strip() or None
        if src.get("nosummary"):
            it.pop("summary", None)
        if src.get("filter") == "ai" and not AI_RE.search(f"{it['title']} {it.get('summary') or ''}"):
            continue
        if src.get("skip_releases") and RELEASE_NOTE_RE.match(it["title"]):
            continue
        merged[pid] = it
    # The same post can come twice from one source under two links (Google files a post in
    # two categories; Import AI has two addresses). Keep the copy seen first.
    first = {}
    for it in sorted(merged.values(), key=lambda i: (i.get("seen") or 0, i["id"])):
        key = (it["src"], title_key(it["title"]))
        other = first.get(key)
        if other is not None and abs((other["ts"] or 0) - (it["ts"] or 0)) <= 3 * DAY:
            del merged[it["id"]]
        else:
            first[key] = it
    labs = {s["id"] for s in sources if is_lab(s)}
    # Cards sort by when we first saw them, so fresh posts land on top. A post we only saw
    # well after it was published (a late run, a list that adds older items) goes to its
    # real time instead of jumping above newer stories.
    for it in merged.values():
        if it.get("seen") and it["ts"] and it["seen"] > it["ts"] + LATE_SECS:
            it["seen"] = it["ts"] + LATE_SECS
    ranked = sorted(merged.values(), key=lambda i: i["ts"], reverse=True)
    # Day ranks: within each source and UTC day, 1 is the best card. Readers see the top
    # perDay (3 by default) and can pick Fewer (1) or More (10) per source in newer readers.
    ranked = day_ranks(ranked, by_id, {i["id"]: i.get("dr") for i in prev.values()})
    picks = pick_items(tab, sources, seen_before)
    pick_ids = {i["id"] for i in picks}
    ranked = picks + [i for i in ranked if i["id"] not in pick_ids]
    others = [i for i in ranked if i["src"] not in labs][:CAP[tab]]
    items = sorted(others + [i for i in ranked if i["src"] in labs], key=lambda i: i["ts"], reverse=True)
    add_previews(items, sources)
    for i in items:
        if not i.get("image"):
            i.pop("image", None)
        if not i.get("summary"):
            i.pop("summary", None)
    save(f"{tab}.v2.json", {"updated": NOW, "rules": RULES_VERSION, "items": items})
    # Older readers use this file: each source's default share, no extras.
    per_day = {s["id"]: s.get("perDay", PER_DAY) for s in sources}
    default = [i for i in items if i.get("dr") is None or i["dr"] <= per_day.get(i["src"], PER_DAY)]
    save(f"{tab}.json", {"updated": NOW, "rules": RULES_VERSION, "items": default})
    return len(default)


# ---------------------------------------------------------------- repos

def repos_in(*blobs):
    found = []
    for b in blobs:
        for owner, repo in GH.findall(b or ""):
            repo = re.sub(r"\.git$", "", repo).rstrip(".")
            if owner.lower() in GH_RESERVED or not repo or repo.startswith("."):
                continue
            full = f"{owner}/{repo}"
            if full.lower() not in (f.lower() for f in found):
                found.append(full)
    return found


def repo_candidates(sources, fetched):
    cands, cutoff = {}, NOW - 7 * DAY
    for src in sources:
        entries = fetched[src["id"]][0]
        names = []
        if src.get("kind") in ("hf_models", "hf_spaces", "picks"):
            continue
        if src.get("kind") == "hf_papers":
            for x in entries if isinstance(entries, list) else []:
                p = x.get("paper") or {}
                if p.get("githubRepo"):
                    names += repos_in(p["githubRepo"])
        else:
            for e in entries[:60]:
                t = when(e)
                if t and t < cutoff:
                    continue
                blobs = [e.get("link")] if src.get("linkonly") else \
                    [e.get("link"), e.get("summary")] + [c.get("value") for c in e.get("content") or []]
                names += repos_in(*blobs)
        for full in names:
            c = cands.setdefault(full.lower(), {"full": full, "via": []})
            if src["id"] not in c["via"]:
                c["via"].append(src["id"])
        fetched[src["id"]][3]["repos"] = len(set(n.lower() for n in names))
    return cands


def gh_repo(full):
    h = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if TOKEN:
        h["Authorization"] = f"Bearer {TOKEN}"
    try:
        d = json.loads(get(f"https://api.github.com/repos/{full}", headers=h))
    except urllib.error.HTTPError as ex:
        if ex.code in (404, 451):
            return {"missing": True}
        raise
    return {
        "full": d["full_name"], "desc": d.get("description") or "", "stars": d.get("stargazers_count", 0),
        "lang": d.get("language"), "topics": d.get("topics") or [], "url": d["html_url"],
        "home": d.get("homepage") or None, "fork": d.get("fork", False), "archived": d.get("archived", False),
        "created": calendar.timegm(time.strptime(d["created_at"], "%Y-%m-%dT%H:%M:%SZ")),
        "license": (d.get("license") or {}).get("spdx_id"),
        "avatar": (d.get("owner") or {}).get("avatar_url"),
    }


def is_ai(meta):
    if set(t.lower() for t in meta.get("topics", [])) & AI_TOPICS:
        return True
    return bool(AI_RE.search(f"{meta.get('full', '')} {meta.get('desc', '')}"))


def build_repos(sources, fetched, state):
    known = state.setdefault("repos", {})
    cands = repo_candidates(sources, fetched)
    today = time.strftime("%Y-%m-%d", time.gmtime(NOW))
    calls = 0
    # Look up new candidates first, then refresh stale ones while budget lasts.
    order = sorted(cands, key=lambda k: k in known)
    order += [k for k in known if k not in cands]
    for key in order:
        st = known.get(key)
        stale = not st or NOW - st.get("fetched", 0) > (12 * 3600 if st.get("ai") else 7 * DAY)
        if not stale or calls >= GH_CALLS:
            continue
        if not st and key not in cands:
            continue
        calls += 1
        try:
            meta = gh_repo((st or {}).get("meta", {}).get("full") or cands[key]["full"])
        except Exception as ex:
            log("github api", key, ex)
            if "403" in str(ex) or "429" in str(ex):
                break
            continue
        st = known.setdefault(key, {"first": NOW, "via": []})
        st["fetched"] = NOW
        if meta.get("missing"):
            st["ai"] = False
            continue
        st["meta"] = meta
        st["ai"] = is_ai(meta) and not meta["fork"] and not meta["archived"]
        hist = st.setdefault("stars", {})
        hist[today] = meta["stars"]
        for d in sorted(hist)[:-10]:
            del hist[d]
    for key, c in cands.items():
        st = known.get(key)
        if st:
            for v in c["via"]:
                if v not in st.setdefault("via", []):
                    st["via"].append(v)
    # Forget sources that were removed, and repos that only they found.
    live = {s["id"] for s in sources}
    for key in list(known):
        st = known[key]
        st["via"] = [v for v in st.get("via", []) if v in live]
        if not st["via"]:
            del known[key]
    cutoff = NOW - KEEP_DAYS["repos"] * DAY
    for key in [k for k, st in known.items() if st.get("first", NOW) < cutoff and k not in cands]:
        del known[key]

    items = []
    for key, st in known.items():
        m = st.get("meta")
        if not st.get("ai") or not m or st.get("first", 0) < cutoff:
            continue
        trending = any(v.startswith("gh-trending") for v in st["via"])
        if m["stars"] < REPO_MIN_STARS and not trending:
            continue
        it = {"id": "gh:" + key, "src": st["via"][0], "via": st["via"], "title": m["full"],
              "summary": trim(m["desc"]), "url": m["url"], "ts": st["first"], "seen": st["first"],
              "stars": m["stars"], "lang": m["lang"], "topics": m["topics"][:4],
              "license": m["license"], "created": m["created"], "home": m["home"]}
        if m.get("avatar"):
            it["image"] = m["avatar"] + ("&" if "?" in m["avatar"] else "?") + "s=128"
        hist = st.get("stars", {})
        if today in hist:
            age = lambda d: NOW - calendar.timegm(time.strptime(d, "%Y-%m-%d"))
            older = [d for d in sorted(hist) if d != today and age(d) <= 7.5 * DAY]
            if older:
                it["gain"] = hist[today] - hist[older[0]]
                it["gainDays"] = max(1, round(age(older[0]) / DAY))
        items.append({k: v for k, v in it.items() if v not in (None, "", [])})
    items += hf_model_items(sources, fetched, state)
    prev_repos = {i["id"]: i.get("seen") for i in load(os.path.join(PREV, "repos.json"), {}).get("items", [])}
    picks = pick_items("repos", sources, prev_repos)
    items = picks + [i for i in items if i.get("url") not in {p["url"] for p in picks}]
    items.sort(key=lambda i: i["ts"], reverse=True)
    items = items[:CAP["repos"]]
    save("repos.json", {"updated": NOW, "items": items})
    log(f"repos: {len(cands)} candidates, {calls} GitHub lookups, {len(items)} shown")
    return len(items), len(cands), calls


def hf_model_items(sources, fetched, state):
    """Hugging Face trending models as Repos cards. Only the current top few show; likes stand in for stars."""
    known = state.setdefault("hf", {})
    today = time.strftime("%Y-%m-%d", time.gmtime(NOW))
    out, current = [], set()
    for src in sources:
        space = src.get("kind") == "hf_spaces"
        if src.get("kind") not in ("hf_models", "hf_spaces"):
            continue
        entries = fetched[src["id"]][0]
        rows = entries if isinstance(entries, list) else []
        if not space:
            names = {(m.get("id") or "").lower() for m in rows}
            def copy_of_listed(m):
                tags = m.get("tags") or []
                if any(t.startswith(("base_model:quantized:", "base_model:adapter:", "base_model:merge:")) for t in tags):
                    return True
                return any(t.startswith("base_model:finetune:") and t.split(":", 2)[2].lower() in names for t in tags)
            rows = [m for m in rows if not REUPLOAD_RE.search(m.get("id") or "") and not copy_of_listed(m)]
        else:
            rows = [m for m in rows if not SPACE_SKIP_RE.search(m.get("id") or "")]
        for m in rows[:src.get("top", 15)]:
            mid = m.get("id") or m.get("modelId")
            if not mid or "/" not in mid:
                continue
            if space:
                current.add("spaces/" + mid)
                st = known.setdefault("spaces/" + mid, {"first": NOW})
                hist = st.setdefault("likes", {})
                likes = m.get("likes") or 0
                hist[today] = likes
                for d in sorted(hist)[:-10]:
                    del hist[d]
                sdk = {"gradio": "Gradio app", "streamlit": "Streamlit app", "docker": "Docker app",
                       "static": "Web app"}.get((m.get("sdk") or "").lower(), "App")
                it = {"id": "hfs:" + mid, "src": src["id"], "via": [src["id"]], "title": mid,
                      "summary": f"Live AI demo from {mid.split('/')[0]}, trending on Hugging Face. Try it in your browser.",
                      "url": f"https://huggingface.co/spaces/{mid}", "ts": st["first"], "seen": st["first"],
                      "stars": likes, "lang": sdk}
                older = [d for d in sorted(hist) if d != today and
                         NOW - calendar.timegm(time.strptime(d, "%Y-%m-%d")) <= 7.5 * DAY]
                if older and likes > hist[older[0]]:
                    it["gain"] = likes - hist[older[0]]
                    it["gainDays"] = max(1, round((NOW - calendar.timegm(time.strptime(older[0], "%Y-%m-%d"))) / DAY))
                out.append(it)
                continue
            current.add(mid)
            st = known.setdefault(mid, {"first": NOW})
            likes, downloads = m.get("likes") or 0, m.get("downloads") or 0
            hist = st.setdefault("likes", {})
            hist[today] = likes
            for d in sorted(hist)[:-10]:
                del hist[d]
            org = mid.split("/")[0]
            kind = (m.get("pipeline_tag") or "").replace("-", " ").capitalize() or None
            tags = m.get("tags") or []
            lic = next((t.split(":", 1)[1] for t in tags if t.startswith("license:")), None)
            what = f"{kind} model" if kind else "Model"
            it = {"id": "hf:" + mid, "src": src["id"], "via": [src["id"]], "title": mid,
                  "summary": f"{what} from {org}, trending on Hugging Face. {downloads:,} downloads in the last month.",
                  "url": f"https://huggingface.co/{mid}", "ts": st["first"], "seen": st["first"],
                  "stars": likes, "lang": kind, "license": lic}
            older = [d for d in sorted(hist) if d != today and
                     NOW - calendar.timegm(time.strptime(d, "%Y-%m-%d")) <= 7.5 * DAY]
            if older and likes > hist[older[0]]:
                it["gain"] = likes - hist[older[0]]
                it["gainDays"] = max(1, round((NOW - calendar.timegm(time.strptime(older[0], "%Y-%m-%d"))) / DAY))
            out.append({k: v for k, v in it.items() if v not in (None, "", [])})
    for mid in [k for k in known if k not in current and NOW - known[k].get("first", NOW) > 30 * DAY]:
        del known[mid]
    return out


# ---------------------------------------------------------------- prices

PRICE_FIELDS = ("input", "output", "cache", "batch_input", "batch_output")


def _norm(text):
    """"Qwen/Qwen3.5-122B-A10B", "claude-opus-4.5" and "Claude Opus 4.5" all become comparable."""
    text = (text or "").lower().rsplit("/", 1)[-1]
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


def release_dates(catalog_path="catalog.json"):
    """Release date of every catalog model, by normalized id and by normalized name."""
    catalog = load(catalog_path, {}) or {}
    index = {}
    for key, m in catalog.items():
        date = m.get("release_date")
        if not date:
            continue
        lab = (key.split("/", 1)[0] + " " + (m.get("lab") or "")).lower()
        for k in {_norm(key), _norm(m.get("id")), _norm(m.get("name"))}:
            if k:
                index.setdefault(k, []).append((lab, date))
    return index


def released_for(m, index):
    """The model's release date from our catalog, or None. A same-named model from the
    price list's vendor wins; otherwise the earliest date (the original, not a re-listing)."""
    for k in (_norm(m.get("api_id")), _norm(m.get("name"))):
        found = index.get(k)
        if not found:
            continue
        vendor = (m.get("vendor") or "").lower()
        own = [d for lab, d in found if vendor and vendor in lab]
        return min(own or [d for _, d in found])
    return None


# API Price Index (CC BY 4.0, credit "API Price Index"): fills in models.dev prices, and is the backup.
# It lists every host; we keep only a lab's own API, so prices match what the lab charges.
INDEX_PRICES = "https://apipriceindex.com/api/all.json"
INDEX_MAKERS = {"openai", "anthropic", "google", "xai", "mistral", "deepseek", "alibaba", "moonshot",
                 "z-ai", "minimax", "cohere", "meta", "baidu", "reka", "stepfun", "xiaomi", "tencent",
                 "longcat", "upstage", "liquid", "inception", "poolside"}
# The same lab under the price list's id and our catalog's id.
MAKER_LABS = {"z-ai": {"zhipuai", "z-ai", "zai"}, "zhipuai": {"zhipuai", "z-ai", "zai"},
              "moonshot": {"moonshotai", "moonshot"}, "moonshotai": {"moonshotai", "moonshot"},
              "alibaba": {"alibaba", "qwen"}, "google": {"google", "gemini"}, "meta": {"meta", "meta-llama"},
              "xai": {"xai", "x-ai"}, "mistral": {"mistral", "mistralai"}, "longcat": {"meituan", "longcat"}}


# One name per lab across all price sources: price alerts save the labs a user picked by name.
VENDOR_NAMES = {"openai": "OpenAI", "anthropic": "Anthropic", "google": "Google", "xai": "xAI",
                "mistral": "Mistral", "deepseek": "DeepSeek", "alibaba": "Qwen", "moonshot": "Moonshot AI",
                "moonshotai": "Moonshot AI", "z-ai": "Z.ai", "zhipuai": "Z.ai", "minimax": "MiniMax",
                "cohere": "Cohere", "meta": "Meta"}
# The labs' own API listings on models.dev (not resellers such as Bedrock or OpenRouter).
MODELS_DEV_LABS = ("openai", "anthropic", "google", "xai", "mistral", "deepseek", "alibaba", "moonshotai",
                   "zhipuai", "minimax", "cohere", "meta")


def catalog_labs():
    """Which lab made each model in our catalog, by normalized id and name."""
    lab_of = {}
    for key, m in (load("catalog.json", {}) or {}).items():
        for k in {_norm(key), _norm(m.get("id")), _norm(m.get("name"))}:
            if k:
                lab_of.setdefault(k, key.split("/", 1)[0].lower())
    return lab_of


def _context(n):
    if not isinstance(n, (int, float)) or n <= 0:
        return None
    if n >= 1_000_000:
        v = n / 1_000_000
        return (f"{v:.2f}".rstrip("0").rstrip(".")) + "M"
    return f"{round(n / 1000)}K"


def index_prices():
    """API Price Index, turned into the llmprices.org shape the rest of this job reads."""
    data = json.loads(get(INDEX_PRICES, accept="application/json"))
    lab_of = catalog_labs()
    models, seen = [], set()
    for x in data.get("models", []):
        p = x.get("pricing") or {}
        prov = (x.get("provider") or {}).get("id", "")
        if x.get("category") != "llm-chat" or prov not in INDEX_MAKERS:
            continue
        if p.get("input_per_mtok") is None or p.get("output_per_mtok") is None:
            continue
        name = re.sub(r"\s*\([^)]*\)\s*$", "", x.get("name") or "")
        api = (x.get("api") or {}).get("model") or x.get("base_model") or name
        # A lab hosting someone else's model (Claude on Google Cloud) is not that model's price.
        lab = lab_of.get(_norm(api)) or lab_of.get(_norm(name))
        if lab and lab not in MAKER_LABS.get(prov, {prov}):
            continue
        if api in seen:
            continue
        seen.add(api)
        m = {"name": name, "api_id": api, "vendor": VENDOR_NAMES.get(prov) or (x.get("provider") or {}).get("name") or prov,
             "input": p["input_per_mtok"], "output": p["output_per_mtok"],
             "cache": p.get("cached_input_per_mtok"), "context_window": _context(x.get("context_window")),
             "pricingUrl": p.get("source_url"), "verified": (p.get("verified_at") or "")[:10] or None,
             "index_release": x.get("release_date")}
        models.append({k: v for k, v in m.items() if v is not None})
    if len(models) < 20:
        raise ValueError(f"price index looks incomplete ({len(models)} models)")
    meta = {"source": "API Price Index", "sourceUrl": "https://apipriceindex.com",
            "license": "CC BY 4.0", "updated": (data.get("as_of") or "")[:10] or None}
    return models, meta


def models_dev_prices():
    """Main price source: each lab's own listing on models.dev (MIT), the same data as Releases.
    New models are priced the day they come out."""
    data = json.loads(get("https://models.dev/api.json", accept="application/json"))
    lab_of = catalog_labs()
    models = []
    for lab in MODELS_DEV_LABS:
        for mid, m in ((data.get(lab) or {}).get("models") or {}).items():
            # A lab's API also serves other labs' models (DeepSeek on Alibaba Cloud); skip those.
            maker = lab_of.get(_norm(mid)) or lab_of.get(_norm(m.get("name")))
            if maker and maker not in MAKER_LABS.get(lab, {lab}):
                continue
            cost = m.get("cost") or {}
            if cost.get("input") is None or cost.get("output") is None:
                continue
            if m.get("status") == "deprecated":
                continue
            # Token prices only: image, video and speech models are priced per item or second.
            if "text" not in ((m.get("modalities") or {}).get("output") or ["text"]):
                continue
            x = {"name": m.get("name") or mid, "api_id": mid, "vendor": VENDOR_NAMES.get(lab, lab),
                 "input": cost["input"], "output": cost["output"], "cache": cost.get("cache_read"),
                 "context_window": _context((m.get("limit") or {}).get("context")),
                 "index_release": m.get("release_date")}
            models.append({k: v for k, v in x.items() if v is not None})
    if len(models) < 50:
        raise ValueError(f"models.dev prices look incomplete ({len(models)} models)")
    meta = {"source": "models.dev", "sourceUrl": "https://models.dev", "license": "MIT",
            "updated": time.strftime("%Y-%m-%d", time.gmtime(NOW))}
    return models, meta


def fill_from_index(models, index_models):
    """Adds what models.dev lacks from API Price Index: the pricing page link, the day the price was
    checked, a cached price when missing, and models.dev hasn't listed yet. models.dev prices win."""
    by_key = {}
    for x in index_models:
        for k in {_norm(x.get("api_id")), _norm(x.get("name"))}:
            if k:
                by_key.setdefault((x["vendor"], k), x)
    used = set()
    for m in models:
        match = by_key.get((m["vendor"], _norm(m["api_id"]))) or by_key.get((m["vendor"], _norm(m["name"])))
        if not match:
            continue
        used.add(id(match))
        for k in ("pricingUrl", "verified", "cache", "context_window"):
            if m.get(k) is None and match.get(k) is not None:
                m[k] = match[k]
    names = {(m["vendor"], _norm(m["name"])) for m in models}
    extra = [x for x in index_models if id(x) not in used and (x["vendor"], _norm(x["name"])) not in names]
    return models + extra


# ts 1796817600 = 2026-12-09 12:00 UTC
SEED_CHANGES = [
    {"model": "gpt-5.6-sol", "name": "GPT-5.6 Sol", "vendor": "OpenAI", "kind": "change",
     "field": "input", "old": 4.0, "new": 5, "ts": 1796817600},
    {"model": "gpt-5.6-sol", "name": "GPT-5.6 Sol", "vendor": "OpenAI", "kind": "change",
     "field": "output", "old": 20.0, "new": 30, "ts": 1796817600},
]


def build_prices():
    prev = load(os.path.join(PREV, "prices.json"), {})
    try:
        # Order: models.dev, filled in from API Price Index; API Price Index alone; llmprices.org.
        try:
            index_models, index_meta = index_prices()
        except Exception as ex:
            log("API Price Index failed", ex)
            index_models, index_meta = None, None
        try:
            models, meta = models_dev_prices()
            if index_models:
                models = fill_from_index(models, index_models)
                meta["license"] = "MIT and CC BY 4.0"
                meta["also"] = "API Price Index"
                meta["alsoUrl"] = "https://apipriceindex.com"
        except Exception as ex:
            log("models.dev prices failed", ex)
            if index_models:
                models, meta = index_models, index_meta
            else:
                data = json.loads(get("https://llmprices.org/api/v1/prices", accept="application/json"))
                models = data["models"]
                meta = {"source": "llmprices.org", "sourceUrl": "https://llmprices.org",
                        "license": "CC BY 4.0", "updated": data.get("updated")}
    except Exception as ex:
        log("prices failed", ex)
        if prev:
            # Release dates come from our own catalog, so they still get filled in.
            index = release_dates()
            for x in prev.get("models", []):
                if not x.get("released"):
                    r = released_for(x, index)
                    if r:
                        x["released"] = r
            save("prices.json", prev)
        return f"failed: {ex}"[:120]
    before = {m["api_id"]: m for m in prev.get("models", [])}
    changes = prev.get("changes", [])
    # Two sources never quite agree; comparing across a switch would alert price changes
    # (and "new" models) that never happened. Changes count only within one source.
    same_source = prev.get("source", "llmprices.org") == meta["source"]
    if before and same_source:
        for m in models:
            old = before.get(m["api_id"])
            if not old:
                changes.append({"model": m["api_id"], "name": m["name"], "vendor": m["vendor"],
                                "kind": "new", "ts": NOW})
                continue
            for f in PRICE_FIELDS:
                if old.get(f) is not None and m.get(f) is not None and old[f] != m[f]:
                    changes.append({"model": m["api_id"], "name": m["name"], "vendor": m["vendor"],
                                    "kind": "change", "field": f, "old": old[f], "new": m[f], "ts": NOW})
            if m.get("price_change_date") and m.get("price_change_date") != old.get("price_change_date"):
                changes.append({"model": m["api_id"], "name": m["name"], "vendor": m["vendor"],
                                "kind": "announced", "date": m["price_change_date"],
                                "input": m.get("input_after"), "output": m.get("output_after"), "ts": NOW})
    # One-time backfill of a change both price sources agree on that was missed while llmprices.org
    # was stale (OpenAI's GPT-5.6 Sol launch price of $4/$20 ended; $5/$30 confirmed Dec 9, date approximate).
    for c in SEED_CHANGES:
        if not any(x.get("model") == c["model"] and x.get("field") == c["field"] and x.get("kind") == "change"
                   and x.get("new") == c["new"] for x in changes):
            changes.append(dict(c))
    changes = [c for c in changes if c["ts"] >= NOW - 180 * DAY][-400:]
    keep = ("name", "api_id", "vendor", "input", "output", "cache", "batch_input", "batch_output",
            "context_window", "price_change_date", "input_after", "output_after", "deprecated")
    # "listed": the day a model first showed up in this price list (known from Nov 2026 on).
    # "released": its release date from our catalog. The app's Newest sort uses it, else "listed".
    listed_from_log = {}
    for c in changes:
        if c.get("kind") == "new":
            listed_from_log.setdefault(c["model"], time.strftime("%Y-%m-%d", time.gmtime(c["ts"])))
    index = release_dates()
    today = time.strftime("%Y-%m-%d", time.gmtime(NOW))
    slim = []
    for m in models:
        x = {k: m[k] for k in keep if m.get(k) is not None}
        old = before.get(m["api_id"], {})
        listed = old.get("listed") or listed_from_log.get(m["api_id"]) or (today if before and same_source and not old else None)
        if listed:
            x["listed"] = listed
        released = released_for(m, index) or m.get("index_release")
        if released:
            x["released"] = released
        primary = next((p for p in m.get("prices") or [] if p.get("primary")), None)
        if primary and primary.get("source"):
            x["pricingUrl"] = primary["source"].get("url")
            x["verified"] = primary["source"].get("verified_at")
        for k in ("pricingUrl", "verified"):  # set directly by models.dev and API Price Index rows
            if m.get(k) and not x.get(k):
                x[k] = m[k]
        slim.append(x)
    out = {"updated": NOW, "sourceUpdated": meta["updated"], "source": meta["source"],
           "sourceUrl": meta["sourceUrl"], "license": meta["license"], "also": meta.get("also"),
           "alsoUrl": meta.get("alsoUrl"), "models": slim, "changes": changes}
    save("prices.json", {k: v for k, v in out.items() if v is not None})
    return f"ok from {meta['source']}, {len(models)} models, {len(changes)} changes on record"


# ---------------------------------------------------------------- main

def home_of(s):
    if s["home"] == "$STORE_URL":
        return os.environ.get("STORE_URL") or "https://play.google.com/store/apps"
    return s["home"]


def main():
    os.makedirs(OUT, exist_ok=True)
    sources = load(SOURCES, [])
    state = load(os.path.join(PREV, "state.json"), {})
    if state.get("v") != STATE_VERSION:
        state = {"v": STATE_VERSION}
    global STATE
    STATE = state
    hn = state.get("hn", {})
    for k in [k for k, h in hn.items() if not h or h[-1][0] < NOW - 3 * DAY]:
        del hn[k]
    # Several sources share a feed URL (one for news, one for repos), so fetch each URL once.
    by_url, fetched = {}, {}
    with cf.ThreadPoolExecutor(12) as pool:
        futs = {}
        for s in sources:
            key = json.dumps(s["url"])
            if key not in futs:
                futs[key] = pool.submit(fetch_source, s)
        for key, fut in futs.items():
            by_url[key] = fut.result()
    for s in sources:
        entries, used, err = by_url[json.dumps(s["url"])]
        fetched[s["id"]] = (entries, used, err, {})

    prune_previews()
    counts = {}
    for tab in ("news", "products"):
        counts[tab] = build_tab(tab, [s for s in sources if s["tab"] == tab], fetched)
    counts["repos"], cands, calls = build_repos([s for s in sources if s["tab"] == "repos"], fetched, state)
    prices = build_prices()

    out_sources = []
    for s in sources:
        entries, used, err, stats = fetched[s["id"]]
        prev_ok = (state.get("health", {}).get(s["id"]) or {}).get("lastOk")
        ok = err is None
        state.setdefault("health", {})[s["id"]] = {"lastOk": NOW if ok else prev_ok, "error": err}
        out_sources.append({k: v for k, v in {
            "id": s["id"], "name": s["name"], "tab": s["tab"], "group": s["group"], "home": home_of(s),
            "desc": s.get("desc"), "on": s.get("on", True), "ok": ok,
            **({"defaultOff": True} if s.get("defaultOff") else {}),
            **({"perDay": s.get("perDay", PER_DAY)} if s["tab"] in ("news", "products") else {}),
        }.items() if v is not None})
        report.append(f"| {s['tab']} | {s['id']} | {'ok' if ok else 'FAIL'} | {len(entries)} | "
                      f"{stats.get('kept', stats.get('repos', ''))} | {(used or '')[:70]} | {err or ''} |")
    save("sources.json", {"updated": NOW, "sources": out_sources})
    save("state.json", state)
    with open(os.path.join(OUT, "report.md"), "w") as f:
        f.write(f"# Feed report {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(NOW))}\n\n")
        f.write(f"News {counts['news']}, Products {counts['products']}, Repos {counts['repos']} "
                f"({cands} candidates, {calls} GitHub lookups). Prices: {prices}\n\n")
        og = state.get("og_stats", [])
        f.write("Preview images: " + ", ".join(f"read {o['read']}, found {o['found']}, failed {o['failed']}" for o in og) + "\n\n")
        f.write("| tab | source | status | entries | kept/repos | url | error |\n|---|---|---|---|---|---|---|\n")
        f.write("\n".join(report) + "\n")
    log(open(os.path.join(OUT, "report.md")).read())


main()
