"""Real posts from the labs: what must become a model and what must never alert.
Run: python3 tools/test_official.py"""
import official as O

KNOWN = {O.norm(n) for n in ("GPT-6 Astra", "GPT-6.1 Sol", "GPT-6.3 Astra", "Claude Opus 5.5", "Gemini 4 Neon",
                             "Gemini 4 Hydrogen", "Grok 4.6", "Mistral Large 4", "GPT-Live 1.1")}
YES = [
    ("anthropic", "Introducing Claude Opus 5.6 and Claude Sonnet 5.6", "", ["Claude Opus 5.6", "Claude Sonnet 5.6"]),
    ("anthropic", "Introducing Claude Mythos and Fable 5.1", "", ["Claude Mythos 5.1", "Claude Fable 5.1"]),
    ("openai", "Introducing GPT-6 Sol and Luna", "", ["GPT-6 Sol", "GPT-6 Luna"]),
    ("openai", "Introducing OpenAI Voyager", "The first model we're making available through Voyager is GPT-Ada.", ["GPT-Ada"]),
    ("google", "Introducing Gemini 3.8 Flash and 3.8 Flash Cyber", "", ["Gemini 3.8 Flash", "Gemini 3.8 Flash Cyber"]),
    ("google", "Advancing frontier cyber defense with Gemini Titanium",
     "Today we're introducing Gemini Titanium, our frontier cybersecurity model. Gemini Titanium is a model for defenders.", ["Gemini Titanium"]),
    ("xai", "Introducing Grok 4.7", "", ["Grok 4.7"]),
]
NO = [
    ("openai", "Hebbia sees improvements in financial research with GPT-6 Astra", ""),
    ("openai", "Asana cuts model costs 76x in browser tests with GPT-6.1 Sol", ""),
    ("openai", "A model guide for the GPT-6 family", ""),
    ("openai", "Introducing the Admin plugin for ChatGPT Work and Codex", ""),
    ("openai", "GPT-5.5 Bio Bug Bounty", "Testing our new model GPT-5.5"),
    ("openai", "GPT-Red: Unlocking Self-Improvement for Robustness",
     "Introducing GPT-Red. GPT-Red is an internal-only model for red teaming."),
    ("anthropic", "Introducing Claude Conjectures", "An open catalog made with our models. Claude Conjectures is a model of open science."),
    ("anthropic", "Introducing Claude Design by Anthropic Labs", "Claude Design is powered by our most capable model."),
    ("anthropic", "Introducing Claude Tag", "Claude Tag uses our newest model."),
    ("anthropic", "Updating Claude's constitution", ""),
    ("google", "Google Search gets a major upgrade with Gemini 4 Hydrogen", ""),
    ("google", "See what 5 builders are making with Gemini 4 Neon", ""),
    ("google", "Introducing mid-conversation instructions in the Gemini API", ""),
    ("google", "Introducing EmbeddingGemma for Biomedicine", ""),
    ("google", "Gemini Decision 2: A frontier decision model", ""),
    ("xai", "Grok 4.6 on Amazon Bedrock", ""),
    ("xai", "Introducing Grok Bot", "Grok Bot is our new model of work."),
    ("mistral", "GLM-5.4 is now available on Mistral Cloud, on day zero.", ""),
    ("cohere", "Introducing North Code: The sovereign AI coding platform", "Our first model for code."),
    ("cohere", "Introducing Rerank 5: precise, efficient enterprise document retrieval", ""),
]
bad = 0
for lab, title, summary, want in YES:
    got = [n for n, _ in O.find(lab, title, summary, KNOWN)[0]]
    if got != want:
        bad += 1; print("MISSED", title, "->", got)
for lab, title, summary in NO:
    got = O.find(lab, title, summary, KNOWN)[0]
    if got:
        bad += 1; print("FALSE ALERT", title, "->", got)
assert O.slug("anthropic", "Claude Opus 5.6") == "anthropic/claude-opus-5-6"
assert O.slug("openai", "GPT-6.3 Astra") == "openai/gpt-6.3-astra"
print("failed:" if bad else "all passed:", bad or len(YES) + len(NO))
raise SystemExit(bool(bad))
