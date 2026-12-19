"""Focused checks for the 1.16 card summary and Product Hunt changes in build_feeds.py.

Usage: python3 tools/test_feed_summaries.py [previous output dir]
No network: page reads, Hacker News and the Product Hunt API are faked. With a previous
output dir it also replays the live cards and counts the summaries the change fills.
"""
import json, os, sys, tempfile, types

HERE = os.path.dirname(os.path.abspath(__file__))


def load_module():
    try:
        import feedparser  # noqa: F401
    except ImportError:          # only fetch_source needs it, and these checks don't fetch
        sys.modules["feedparser"] = types.ModuleType("feedparser")
    src = open(os.path.join(HERE, "build_feeds.py")).read()
    src = src[: src.rindex("\nmain()")]          # don't run the job
    tmp = tempfile.mkdtemp()
    mod = types.ModuleType("build_feeds")
    mod.__file__ = os.path.join(HERE, "build_feeds.py")
    sys.argv = ["build_feeds.py", os.path.join(HERE, "sources.json"), tmp, tmp]
    exec(compile(src, "build_feeds.py", "exec"), mod.__dict__)
    mod.log = lambda *a: None
    return mod


def card(**kw):
    base = {"id": kw.get("url", "x")[-16:], "src": "show-hn-ai", "title": "Show HN: Thing", "summary": "",
            "url": "https://example.com/a", "ts": 1, "seen": 1}
    base.update(kw)
    return base


def test_hn_id_and_maker_text(m):
    src = {"id": "show-hn-ai", "url": "https://hnrss.org/show?points=30", "nosummary": True}
    e = {"link": "https://tool.dev/", "title": "Show HN: Tool", "summary": "Article URL: x Points: 40",
         "comments": "https://news.ycombinator.com/item?id=4242", "published_parsed": None}
    it = m.items_from(src, [e])[0]
    assert it["_hnid"] == "4242" and it["summary"] == "", it

    m.get = lambda url, accept="*/*", headers=None: json.dumps(
        {"text": "I built this to <i>search</i> logs faster.<p>It runs locally &amp; is free."}).encode()
    cache = {}
    m.hn_texts([it], cache)
    assert cache[it["id"]]["hx"] == "I built this to search logs faster. It runs locally & is free.", cache
    # The maker's text wins over the page description.
    cache[it["id"]]["d"] = "Tool is a log search app."
    assert m.fill_summary(it, cache[it["id"]], set()).startswith("I built this")
    # No maker text: the page description.
    cache[it["id"]]["hx"] = ""
    assert m.fill_summary(it, cache[it["id"]], set()) == "Tool is a log search app."


def test_hn_failure_is_retried_then_left(m):
    def boom(*a, **k):
        raise OSError("down")
    m.get = boom
    it = card(_hnid="1")
    cache = {}
    for _ in range(m.OG_TRIES):
        m.hn_texts([it], cache)
    assert "hx" not in cache[it["id"]] and cache[it["id"]]["hn"] == m.OG_TRIES
    m.get = lambda *a, **k: b'{"text": "late"}'
    m.hn_texts([it], cache)
    assert "hx" not in cache[it["id"]], "gave up after the tries"


def test_stock_lines_and_title_repeats_are_skipped(m):
    items = [card(id=f"h{n}", src="huggingface-news", title=f"Post {n}", url=f"https://huggingface.co/blog/p{n}") for n in range(4)]
    cache = {f"h{n}": {"d": "We’re on a journey to advance and democratize artificial intelligence through open source and open science."} for n in range(4)}
    cache["h0"] = {"d": "A Blog post by NVIDIA on Hugging Face"}
    generic = m.generic_descriptions(items, cache)
    assert all(m.fill_summary(i, cache[i["id"]], generic) == "" for i in items)
    gh = card(title="Anthropic's Rattle Language", url="https://github.com/anthropics/rattle")
    assert m.fill_summary(gh, {"d": "Contribute to anthropics/rattle development by creating an account on GitHub."}, set()) == ""
    assert m.fill_summary(gh, {"d": "A small typed language for parsers - anthropics/rattle"}, set()) == "A small typed language for parsers"
    same = card(title="Gemini Helium is here", url="https://x.dev/a")
    assert m.fill_summary(same, {"d": "Gemini Helium is here."}, set()) == ""
    # A site line shared by three cards is a tagline even without a known pattern.
    trio = [card(id=f"t{n}", title=f"T{n}", url=f"https://blog.acme.ai/{n}") for n in range(3)]
    c3 = {f"t{n}": {"d": "Acme builds AI for teams everywhere."} for n in range(3)}
    g3 = m.generic_descriptions(trio, c3)
    assert m.fill_summary(trio[0], c3["t0"], g3) == ""
    assert m.fill_summary(trio[0], {"d": "Acme builds AI for teams everywhere."}, set()) != ""


def test_product_hunt_description_and_retry(m):
    m.PH_TOKEN = "x"
    calls = []

    def fake_query(q):
        calls.append(q)
        if len(calls) == 1:
            return {"p0": None, "p1": {"description": "Chord lets you run coding agents from your phone, in one app.",
                                       "thumbnail": {"url": "https://ph-files.imgix.net/t.png"},
                                       "media": [{"type": "video", "url": "https://v"}, {"type": "image", "url": "https://ph-files.imgix.net/g1.png?x=1"}]}}
        return {"p0": {"description": "Offiz runs a team of AI agents on your computer.", "thumbnail": {"url": "https://ph-files.imgix.net/o.svg"}, "media": []}}
    m.ph_query = fake_query
    a = card(id="a", src="producthunt-ai", title="Offiz", summary="A company of AI agents", url="https://www.producthunt.com/products/offiz", _phid="1")
    b = card(id="b", src="producthunt-ai", title="Chord", summary="Agents from your phone", url="https://www.producthunt.com/products/chord", _phid="2")
    cache = {}
    m.ph_thumbs([a, b], cache)
    assert "description" in calls[0]
    assert cache["a"]["pn"] == 1 and "pd" not in cache["a"], "unanswered launch is not saved as 'no picture'"
    assert cache["b"]["u"] == "https://ph-files.imgix.net/g1.png?auto=format&fit=max&w=800", "first gallery image"
    assert cache["b"]["pd"].startswith("Chord lets you")
    m.ph_thumbs([a, b], cache)            # next run: only the missed launch is asked again
    assert len(calls) == 2 and '"1"' in calls[1] and '"2"' not in calls[1]
    assert cache["a"]["pd"].startswith("Offiz runs") and cache["a"]["u"] == "", "svg thumbnails are not used"
    m.ph_thumbs([a, b], cache)
    assert len(calls) == 2, "nothing left to ask"


def test_old_no_picture_entries_are_asked_once_more(m):
    m.PH_TOKEN = "x"
    m.ph_query = lambda q: {"p0": {"description": "Blokay gives AI safe access to your production database.",
                                   "thumbnail": {"url": "https://ph-files.imgix.net/b.jpeg"}, "media": []}}
    it = card(id="old", src="producthunt-ai", title="Blokay", url="https://www.producthunt.com/products/blokay", _phid="9")
    cache = {"old": {"u": "", "t": 1, "ph": 1}}       # what the failed run on Dec 7 left behind
    m.ph_thumbs([it], cache)
    assert cache["old"]["u"].startswith("https://ph-files.imgix.net/b.jpeg") and cache["old"]["pd"]


def test_by_name_backfills_description_but_keeps_picture(m):
    m.PH_TOKEN = "x"
    pages = []

    def fake_query(q):
        pages.append(q)
        return {"posts": {"pageInfo": {"hasNextPage": False}, "edges": [
            {"node": {"name": "TinySearch", "description": "TinySearch is a web search API built for AI agents.",
                      "thumbnail": {"url": "https://ph-files.imgix.net/new.png"}, "media": []}}]}}
    m.ph_query = fake_query
    t = card(id="t", src="producthunt-ai", title="TinySearch", url="https://www.producthunt.com/products/tinysearch", image="https://old.png")
    gone = card(id="g", src="producthunt-ai", title="Vanished", url="https://www.producthunt.com/products/vanished")
    cache = {"t": {"u": "https://old.png", "t": 1, "ph": 2}}
    m.ph_by_name([t, gone], cache)
    assert "description" in pages[0]
    assert cache["t"]["u"] == "https://old.png" and cache["t"]["pd"].startswith("TinySearch is")
    assert cache["g"]["pd"] == "" and cache["g"]["u"] == "", "searched everything: given up"
    m.ph_by_name([t, gone], cache)
    assert len(pages) == 1, "no second search"


def test_name_search_stops_after_a_few_runs_when_not_finished(m):
    m.PH_TOKEN = "x"
    pages = []

    def fake_query(q):
        pages.append(q)
        return {"posts": {"pageInfo": {"hasNextPage": True, "endCursor": "c"}, "edges": [{"node": {"name": "Other"}}]}}
    m.ph_query = fake_query
    ch = card(id="ch", src="producthunt-ai", title="Chord", url="https://www.producthunt.com/products/chord-26f2")
    cache = {"ch": {"u": "", "ph": 1, "ps": 1, "t": 1}}
    for _ in range(m.OG_TRIES + 2):
        m.ph_by_name([ch], cache)
    assert len(pages) == 20 * m.OG_TRIES, len(pages)
    assert cache["ch"]["pd"] == "" and cache["ch"]["u"] == ""


def test_by_link_finds_older_cards_and_leaves_misses_for_the_name_search(m):
    m.PH_TOKEN = "x"
    qs = []

    def fake_query(q):
        qs.append(q)
        return {"p0": {"name": "Raycast Agents", "description": "Raycast Agents run tasks for you from the launcher.",
                       "thumbnail": {"url": "https://ph-files.imgix.net/r.png"}, "media": []},
                "p1": {"name": "Something Else", "description": "Not this one at all, a different launch.", "media": []},
                "p2": None}
    m.ph_query = fake_query
    a = card(id="a", src="producthunt-ai", title="Raycast Agents", url="https://www.producthunt.com/products/raycast-agents", image="https://keep.png")
    b = card(id="b", src="producthunt-ai", title="Chord", url="https://www.producthunt.com/products/chord-26f2cf60")
    c = card(id="c", src="producthunt-ai", title="Gone", url="https://www.producthunt.com/products/gone")
    cache = {"a": {"u": "https://keep.png", "ph": 2, "t": 1}}
    m.ph_by_slug([a, b, c], cache)
    assert 'slug: "raycast-agents"' in qs[0] and 'slug: "chord-26f2cf60"' in qs[0]
    assert cache["a"]["pd"].startswith("Raycast Agents run") and cache["a"]["u"] == "https://keep.png"
    assert "pd" not in cache["b"] and cache["b"]["ps"] == 1, "wrong launch: left for the name search"
    assert "pd" not in cache["c"] and cache["c"]["ps"] == 1
    m.ph_by_slug([a, b, c], cache)
    assert len(qs) == 1, "each card is looked up by link once"


def test_add_previews_end_to_end(m):
    m.PH_TOKEN = ""
    reads = []

    def fake_meta(url):
        reads.append(url)
        return "https://img/p.png", "A clear line about the launch from its own page."
    m.page_meta = fake_meta
    m.get = lambda *a, **k: b'{"text": ""}'
    m.STATE = {"og": {
        "ph": {"u": "https://ph/x.png", "pd": "Long maker description of the launch.", "ph": 1, "t": 1},
        "hn": {"u": "https://img/old.png", "t": 1},           # read before 1.16: picture, no description
    }}
    srcs = [{"id": "producthunt-ai"}, {"id": "show-hn-ai"}, {"id": "verge-ai"}]
    ph = card(id="ph", src="producthunt-ai", title="TinySearch", summary="Web search API", url="https://www.producthunt.com/products/x")
    hn = card(id="hn", src="show-hn-ai", title="Show HN: Tool", url="https://tool.dev/", _hnid="5")
    ok = card(id="ok", src="verge-ai", title="News", summary="Feed summary stays.", url="https://verge.com/a", image="https://i")
    m.add_previews([ph, hn, ok], srcs)
    assert ph["summary"] == "Long maker description of the launch." and ph["image"] == "https://ph/x.png"
    assert hn["summary"] == "A clear line about the launch from its own page." and hn["image"] == "https://img/old.png"
    assert ok["summary"] == "Feed summary stays." and "https://verge.com/a" not in reads
    assert not any("producthunt.com" in u for u in reads), "Product Hunt pages are never read"
    assert all(k not in i for i in (ph, hn, ok) for k in ("_hnid", "_phid"))


def replay(m, prev):
    """The live cards with the saved cache and no network: how many empty summaries get filled."""
    state = json.load(open(os.path.join(prev, "state.json")))
    m.PH_TOKEN = ""
    m.get = lambda *a, **k: b'{"text": ""}'
    m.page_meta = lambda url: ("", "")
    sources = json.load(open(os.path.join(HERE, "sources.json")))
    for tab in ("news", "products"):
        m.STATE = {"og": json.loads(json.dumps(state["og"]))}
        items = json.load(open(os.path.join(prev, f"{tab}.v2.json")))["items"]
        before = sum(not i.get("summary") for i in items)
        m.add_previews(items, [s for s in sources if s["tab"] == tab])
        after = [i for i in items if not i.get("summary")]
        print(f"{tab}: {len(items)} cards, empty summaries {before} -> {len(after)} (pages not read yet stay empty until the job reads them)")
        by = {}
        for i in after:
            by[i["src"]] = by.get(i["src"], 0) + 1
        print("   still empty:", by)


if __name__ == "__main__":
    prev_dir = sys.argv[1] if len(sys.argv) > 1 else None
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t(load_module())
        print("ok", t.__name__)
    if prev_dir:
        replay(load_module(), prev_dir)
