"""Finds new models in the labs' own announcements, before models.dev lists them.

Strict on purpose: a wrong alert is worse than a late one. A post only yields a model when
  1. it is on a lab's own blog and names a model of that lab's own family,
  2. that name is not already known (customer stories are about known models, so they drop out),
  3. the title is worded like a launch, or the post itself says the model is new, and
  4. names without a version number ("Gemini Titanium") are called a model in the post.
Everything else that names something unknown is returned as "unsure", for the report only.
"""
import re

NUM = r"\d+(?:\.\d+)*[a-z]?"
# lab folder on models.dev -> (display name, family names, version written with dashes in ids)
LABS = {
    "openai": ("OpenAI", ["GPT", "Sora", "DALL-E", "Whisper"], False),
    "anthropic": ("Anthropic", ["Claude"], True),
    "google": ("Google", ["Gemini", "Gemma", "Nano Banana", "Veo", "Imagen", "Lyria", "Genie"], False),
    "meta": ("Meta", ["Llama", "Muse"], False),
    "mistral": ("Mistral AI", ["Mistral", "Mixtral", "Ministral", "Magistral", "Devstral", "Codestral",
                               "Voxtral", "Pixtral"], True),
    "cohere": ("Cohere", ["Command", "North", "Aya", "Cohere Transcribe"], False),
    "xai": ("xAI", ["Grok"], False),
    "nvidia": ("NVIDIA", ["Nemotron"], False),
}
# Words that make a name a product, a plan or a paper, not a model.
PRODUCT = set("""code codex build bot enterprise api app apps search studio work cowork business team teams edu
education government gov security science cloud plugin plugins agent agents sdk go store max plus pro-plan partner
partners labs lab academy constitution conjectures workspace workspaces chrome desktop mobile skills connectors
tasks memory projects canvas models model family system card safety x humain compute cup vibe forge platform
notebook university prize challenge fund summit day days week developers developer users user research canada
for in on with ai series bug bounty design openai ui""".split())
# Families whose models always carry a version number: "Claude Design" is never a model.
NEED_NUMBER = {"claude", "mistral", "grok", "north", "aya", "nemotron", "command", "llama"}
# Families where a bare number can be one model ("Grok 4.7"). Elsewhere it names a whole
# generation ("Mistral 5", "Gemini 3.5"), and its members come from models.dev.
BARE_NUMBER = {"grok", "lyria", "genie", "veo", "imagen", "sora", "llama", "nano banana"}
INTERNAL = re.compile(r"\binternal[- ]only\b|\b(?:not|never|no plans to) (?:be )?(?:releas|mak)\w* (?:it|this model|the model)\b", re.I)
# Posts about a launch rather than the launch itself.
FOLLOWUP = re.compile(r"under the hood|system card|addendum|bounty|\bhow (?:we|to)\b|\bguide\b|safety overview|responsibly|deep dive|what \d+ builders", re.I)
# Real models from before this job started that models.dev never listed (or lists under another
# name). A later post about them is not news.
OLDER = ["GPT-Rosalind", "GPT-Red", "GPT-5.3 Instant", "GPT-5.1 Instant", "GPT-5.1 Thinking", "Sora 2",
         "Grok Voice Think Fast 1.0", "Grok Voice Think Fast 2.0", "Grok Imagine 1.5", "Mistral OCR 4",
         "Gemini 3.5 Flash Cyber", "Gemini Robotics 2", "Gemini Robotics", "Voxtral Transcribe 3"]
# Kinds of model the app leaves out on purpose.
SKIP = re.compile(r"\b(embed\w*|\w*embedding\w*|rerank\w*|decision|guard\w*|shield\w*|classifier|moderation|safeguard|parse)\b", re.I)
VERB = r"(?:introducing|announcing|meet|launching|releasing|unveiling|presenting|say hello to)"
DASHES = str.maketrans({"‑": "-", "–": "-", "—": " - ", "·": "-", "’": "'", "\u00a0": " "})


def norm(name):
    n = re.sub(r"\((?:latest|preview|beta)\)|\bpreview\b", " ", name.lower().translate(DASHES))
    n = re.sub(r"[^a-z0-9.]+", " ", n).strip()
    n = re.sub(r"(\d)\.0\b", r"\1", n)
    return re.sub(r"^(?:google|openai|anthropic|meta|nvidia|xai) ", "", n)


def slug(lab, name):
    s = re.sub(r"[^a-z0-9.]+", "-", name.lower().translate(DASHES)).strip("-.")
    return lab + "/" + (s.replace(".", "-") if LABS[lab][2] else s)


def _names(lab, s):
    """Model names of this lab in one line of text, with their position. "X 5.6 and Y 5.6",
    "GPT-6 Sol and Luna" and "Gemini 3.8 Flash and 3.8 Flash Cyber" each give two names."""
    out = []
    fam = "|".join(re.escape(f).replace("\\ ", "[ -]").replace("\\-", "[- ·]") for f in LABS[lab][1])
    tok = rf"(?:{NUM}(?![\w%])|\d+B\b|[A-Z][A-Za-z]*(?![\w']))"
    for m in re.finditer(rf"\b((?:{fam}))((?:[ -]{tok})*)", s):
        family, rest = m.group(1), re.findall(tok, m.group(2))
        tail = s[m.end():]
        while rest and rest[-1].lower() in PRODUCT | {"the", "a", "is", "now", "and", "to", "from"}:
            if len(rest) == 1 or rest[-1].lower() not in {"is", "now", "and", "the", "a", "to", "from", "for", "with", "in", "on"}:
                break
            rest.pop()
        if rest:
            out.append((m.start(), family, rest))
        # a second name sharing the family: "and Luna", "and 3.8 Flash Cyber", "and Fable 5.1"
        second = re.match(rf"\s*(?:and|&|,)\s+((?:{tok})(?:[ -]{tok})*)", tail)
        if rest and second and not re.match(rf"(?:{fam})\b", second.group(1)):
            more = re.findall(tok, second.group(1))
            num = [t for t in rest if re.fullmatch(NUM, t)]
            mnum = [t for t in more if re.fullmatch(NUM, t)]
            if mnum and not num:              # Claude Mythos and Fable 5.1
                out[-1] = (m.start(), family, rest + mnum[-1:])
                out.append((m.start(), family, more))
            elif mnum:                        # Gemini 3.8 Flash and 3.8 Flash Cyber
                out.append((m.start(), family, more))
            elif num and re.fullmatch(NUM, rest[0]):  # GPT-6 Sol and Luna
                out.append((m.start(), family, [rest[0]] + more))
            else:
                out.append((m.start(), family, more + ["?"]))
    res = []
    for pos, family, rest in out:
        joiner = "-" if family in ("GPT",) else " "
        res.append((pos, family + joiner + " ".join(rest), rest))
    return res


def _is_known(name, known):
    n = norm(name)
    # "GPT-6" or "Gemini 4" is a whole family once any member is known.
    return n in known or any(k.startswith(n + " ") for k in known)


def find(lab, title, summary, known, page=None):
    """-> (sure, unsure): lists of (name, reason). [known] holds norm()ed names.
    [page] is a function returning the post's text; it is only called when the title is not enough."""
    title = re.sub(r"\s+", " ", title.translate(DASHES)).strip().rstrip(".")
    summary = (summary or "").translate(DASHES)
    sure, unsure, cache = [], [], {}

    def body():
        if "b" not in cache:
            try:
                cache["b"] = re.sub(r"\s+", " ", ((page() if page else "") or "").translate(DASHES))
            except Exception:
                cache["b"] = ""
        return summary + " . " + cache["b"][:20000]

    def called_new(name):
        n = re.escape(name).replace("\\ ", "[ -]").replace("\\-", "[ -]")
        return re.search(rf"\b(?:introduc|announc|launch|releas|unveil|debut)\w*\b[^.!?]{{0,80}}\b{n}\b", body()[:6000], re.I)

    def called_model(name):
        n = re.escape(name).replace("\\ ", "[ -]").replace("\\-", "[ -]")
        return (re.search(rf"\b{n}\b(?: is|,| -)[^.!?]{{0,90}}\bmodels?\b", body(), re.I)
                or re.search(rf"\bmodel\b[^.!?]{{0,60}}\b(?:is|called|named|,) ?{n}\b", body(), re.I))

    started = re.match(rf"{VERB}\s+(?:the\s+|our\s+(?:new\s+)?|NVIDIA\s+)?", title, re.I)
    head = started.end() if started else 0
    found = _names(lab, title)
    last_launch, last_end = False, None
    for pos, name, rest in found:
        words = [w.lower() for w in rest]
        if _is_known(name, known) or SKIP.search(name) or SKIP.search(title):
            continue
        if FOLLOWUP.search(title):
            unsure.append((name, "a follow-up post"))
            continue
        if any(w in PRODUCT for w in words) or "?" in rest:
            unsure.append((name, "looks like a product name"))
            continue
        after = title[pos:].lower()
        plain = name.lower().replace("-", " ")
        ends = after.replace("-", " ")[len(plain):].strip()
        first = pos <= head + 7
        launch = (started and first) or (first and (ends == "" or re.match(r"(:|- |is (?:now )?(?:here|available)|and |& |,)", ends)
                                                    or after[len(plain):].startswith(":")))
        numbered = any(re.fullmatch(NUM, w) for w in words)
        family = next(f for f in LABS[lab][1] if name.lower().startswith(f.lower())).lower()
        if (not numbered and family in NEED_NUMBER) or len(words) > 5:
            unsure.append((name, "looks like a product name"))
            continue
        if all(re.fullmatch(NUM, w) for w in words) and family not in BARE_NUMBER:
            unsure.append((name, "a whole generation, not one model"))
            continue
        # "Introducing X and Y": Y is launched by the same title.
        gap = title[last_end:pos].strip().lower() if last_end is not None else None
        launch = bool(launch or (gap in ("and", "&", ",", "") and last_launch))
        last_launch, last_end = launch, pos + len(name)
        if numbered and launch:
            sure.append((name, "launch title"))
        elif numbered and called_new(name):
            sure.append((name, "post announces it"))
        elif not numbered and called_model(name) and (launch or called_new(name)):
            sure.append((name, "post calls it a new model"))
        else:
            unsure.append((name, "not clearly a launch"))
    # "Introducing OpenAI Voyager": the model is only named inside the post.
    if sure and INTERNAL.search(body()[:12000]) and not re.search(r"\b(?:available|rolling out|early access|preview)\b", body()[:12000], re.I):
        unsure += [(n, "the post says it stays internal") for n, _ in sure]
        sure = []
    if started and not found:
        for m in re.finditer(r"\b(?:first|new|newest|latest) model\b[^.!?]{0,60}?\b(?:is|called|named),? ([^.!?]{3,40})", body()):
            for pos, name, rest in _names(lab, m.group(1))[:1]:
                words = [w.lower() for w in rest]
                if pos <= 4 and not _is_known(name, known) and not SKIP.search(name) and not any(w in PRODUCT for w in words):
                    if name not in [x[0] for x in sure]:
                        sure.append((name, "named inside the post"))
    return sure, unsure


def same_model(lab, name, day, cat_id, cat_name, cat_day):
    """Whether a catalog entry is the model a lab announced on [day]. Same lab and same name,
    or the same name with only "preview" or a version or date after it, released around then.
    "Gemini 4 Live" is not "Gemini 4 Live Translate"."""
    if cat_id.split("/")[0] != lab:
        return False
    if cat_id == slug(lab, name) or norm(cat_name) == norm(name):
        return True
    if re.fullmatch(re.escape(slug(lab, name)) + r"-(?:preview|beta|latest|\d[\d.-]*)+(?:-preview)?", cat_id):
        return abs(_days(cat_day) - _days(day)) <= 45
    return False


def _days(d):
    import datetime
    d = (d + "-01-01")[:10] if len(d) < 7 else (d + "-01")[:10]
    return datetime.date.fromisoformat(d).toordinal()


def kind_of(name):
    """Type for the app's filters, from the name; None means a text model."""
    n = name.lower()
    if re.search(r"\b(veo|sora|genie|video)\b", n): return "video"
    if re.search(r"\b(nano banana|imagen|image|dall-e|imagine)\b", n): return "image"
    if re.search(r"\b(lyria|whisper|voxtral|live|voice|tts|transcribe|speech|audio|duplex)\b", n): return "audio"
    return None
