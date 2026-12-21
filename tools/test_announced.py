"""The announced.json job without the network. Run: python3 tools/test_announced.py"""
import datetime as dt
import announced as A

TODAY = dt.date(2026, 12, 21)


class Page:
    TEXT = {"u/voyager": "The first model we're making available through Voyager is GPT-Ada. It is a model for hard work."}

    def __init__(self, url): self.url, self.failed = url, url == "u/broken"
    def text(self): return self.TEXT.get(self.url, "")
    def description(self): return "Our new model for the hardest professional work there is, and more."


def cat(**extra):
    c = {"openai/gpt-6-astra": {"name": "GPT-6 Astra", "release_date": "2026-09-04"},
         "google/gemini-4-neon": {"name": "Gemini 4 Neon", "release_date": "2026-11-18"}}
    c.update(extra); return c


def post(lab, title, url, date="2026-12-21"): return {"lab": lab, "title": title, "url": url, "date": date, "summary": ""}


POSTS = [post("openai", "Introducing OpenAI Voyager", "u/voyager"),
         post("anthropic", "Introducing Claude Opus 5.6 and Claude Sonnet 5.6", "u/c"),
         post("openai", "Hex turns analysis into reports with GPT-6 Astra", "u/h"),
         post("openai", "Introducing GPT-6.9 Sol", "u/old", "2026-12-10"),
         post("google", "Introducing Gemini 5 Xenon", "u/broken")]

# Finds the new ones, skips the customer story and the old post.
models, state = [], {}
A.discover(POSTS, cat(), models, state, TODAY, Page)
assert [m["id"] for m in models] == ["openai/gpt-ada", "anthropic/claude-opus-5-6", "anthropic/claude-sonnet-5-6", "google/gemini-5-xenon"], models
assert models[0]["announced"] == "2026-12-21" and models[0]["links"][0]["url"] == "u/voyager"
# A second run changes nothing, and only the page that failed to load is looked at again.
before = [dict(m) for m in models]
A.discover(POSTS, cat(), models, state, TODAY, Page)
assert models == before
assert not any("xenon" in k for k in state["posts"]) and any("voyager" in k for k in state["posts"])

# models.dev lists them later: under the same id, under another id, and one that only looks alike.
c = cat(**{"anthropic/claude-opus-5-6": {"name": "Claude Opus 5.6", "release_date": "2026-12-21"},
           "openai/gpt-ada-preview": {"name": "Ada", "release_date": "2027-01-10"},
           "google/gemini-5-xenon-lite": {"name": "Gemini 5 Xenon Lite", "release_date": "2026-12-22"}})
A.link_up(c, models, [], {})
listed = {m["id"]: m.get("listed") for m in models}
assert listed == {"openai/gpt-ada": "openai/gpt-ada-preview", "anthropic/claude-opus-5-6": "anthropic/claude-opus-5-6",
                  "anthropic/claude-sonnet-5-6": None, "google/gemini-5-xenon": None}, listed
assert c["openai/gpt-ada-preview"]["announced"] == "2026-12-21" and c["openai/gpt-ada-preview"]["announced_id"] == "openai/gpt-ada"
assert "announced" not in c["anthropic/claude-opus-5-6"]  # same day: nothing to add
assert "announced" not in c["google/gemini-5-xenon-lite"]

# The alias file: merge under another name, or drop a wrong one.
A.link_up(c, models, [], {"google/gemini-5-xenon": "google/gemini-5-xenon-lite", "anthropic/claude-sonnet-5-6": ""})
assert {m["id"]: m.get("listed") for m in models}["google/gemini-5-xenon"] == "google/gemini-5-xenon-lite"
assert "anthropic/claude-sonnet-5-6" not in [m["id"] for m in models]

# A model added by hand is not "listed" by its own catalog entry.
own = [{"id": "x", "name": "x"}]
c = cat(**{"google/gemini-titanium": {"name": "Gemini Titanium", "release_date": "2026-12-16", "announced": "2026-12-16", "unreleased": True}})
m = [{"id": "google/gemini-titanium", "name": "Gemini Titanium", "announced": "2026-12-16"}]
A.link_up(c, m, [], {})
assert "listed" not in m[0]

# Anthropic's page.
html = """<article><a href="/claude-x"><time>Dec 21, 2026</time><h2 class="h">Introducing Claude Opus 5.6</h2><p>More.</p></a></article>
<a href="/news/two"><h4>No date here</h4></a><a href="https://www.anthropic.com/three"><time>Sep 9, 2026</time><h4>Scenarios</h4></a>"""
got = A.anthropic_posts(html)
assert [(p["title"], p["date"], p["url"]) for p in got] == [
    ("Introducing Claude Opus 5.6", "2026-12-21", "https://www.anthropic.com/claude-x"),
    ("Scenarios", "2026-09-09", "https://www.anthropic.com/three")], got
assert A.shorten("One \u2014 two.") == "One, two."
print("all passed")
