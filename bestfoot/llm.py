"""Second opinion on the shortlist and bio drafts, using a model served by Ollama on this computer."""
import base64
import json
import re

import httpx

from . import config


class ModelError(Exception):
    pass


class BadAnswer(ModelError):
    """The model replied, but not with something usable. Worth another try."""


def local_models():
    """[(name, can_see)] for models stored here. Ollama's cloud models are left out on purpose."""
    try:
        with httpx.Client(base_url=config.OLLAMA, timeout=5, trust_env=False) as c:
            tags = c.get("/api/tags").json().get("models", [])
            out = []
            for t in tags:
                if t.get("remote_host") or t.get("remote_model") or "cloud" in t["name"].rsplit(":", 1)[-1]:
                    continue
                caps = c.post("/api/show", json={"model": t["name"]}).json().get("capabilities", [])
                if "completion" in caps:
                    out.append((t["name"], "vision" in caps))
            return sorted(out, key=lambda m: not m[1])
    except (httpx.HTTPError, ValueError, KeyError):
        return []


def chat(model, prompt, schema, images=(), temperature=.2, limit=500, timeout=600, seed=None):
    msg = {"role": "user", "content": prompt}
    if images:
        msg["images"] = [base64.b64encode(i).decode() for i in images]
    try:
        r = httpx.post(f"{config.OLLAMA}/api/chat", timeout=timeout, trust_env=False, json={
            "model": model, "stream": False, "think": False, "format": schema, "keep_alive": "3m",
            "options": {"temperature": temperature, "num_ctx": 4096, "num_predict": limit, **({"seed": seed} if seed else {})}, "messages": [msg]})
        r.raise_for_status()
        return json.loads(r.json()["message"]["content"])
    except httpx.HTTPError as e:
        raise ModelError(f"The local model did not answer ({type(e).__name__}). Check that Ollama is running.") from e
    except (ValueError, KeyError) as e:
        raise BadAnswer("The local model gave an unusable answer. Try again.") from e


REVIEW = {"type": "object", "properties": {
    "caption": {"type": "string"},
    "just_posing": {"type": "boolean"}, "knees_or_feet_visible": {"type": "boolean"}, "outdoors": {"type": "boolean"},
    "hobby": {"type": "string"},
    "sunglasses": {"type": "boolean"}, "mirror_selfie": {"type": "boolean"}, "child_visible": {"type": "boolean"},
    "messy_background": {"type": "boolean"}, "is_screenshot_or_document": {"type": "boolean"}},
    "required": ["caption", "just_posing", "knees_or_feet_visible", "outdoors", "hobby", "sunglasses", "mirror_selfie", "child_visible",
                 "messy_background", "is_screenshot_or_document"]}

REVIEW_PROMPT = """Look at this photo and fill in the form. Report only what is clearly visible.
caption: one plain factual sentence, under 18 words, no names, no praise.
just_posing: true if the main person is only standing, sitting or smiling for the camera. false if they are in the middle of doing something.
knees_or_feet_visible: true only if the main person's knees or feet are inside the picture.
outdoors: true if the photo was taken outside.
hobby: if the photo clearly shows a hobby or sport, name it in 1 to 3 words (for example "cycling"). Otherwise an empty string.
sunglasses: true only if the main person has dark glasses over their eyes.
mirror_selfie: true only if the photo was taken into a mirror.
child_visible: true if any baby or child is in the photo.
messy_background: true only for clutter such as laundry, rubbish or an untidy room.
is_screenshot_or_document: true for screenshots, documents, memes and pictures of a screen."""


def review(model, jpeg):
    d = chat(model, REVIEW_PROMPT, REVIEW, [jpeg])
    d["hobby"] = d["hobby"].strip().strip(".").lower()
    if d["hobby"] in ("none", "n/a", "no", "unknown", "empty", "empty string") or len(d["hobby"]) > 30:
        d["hobby"] = ""
    return d


CRITERIA = ("face", "light", "focus", "background", "expression", "life")
_TEN = {"type": "integer", "minimum": 1, "maximum": 10}
RATING = {"type": "object", "properties": {"works": {"type": "string", "maxLength": 130}, "distraction": {"type": "string", "maxLength": 60},
                                           **{c: _TEN for c in CRITERIA}}, "required": ["works", "distraction", *CRITERIA]}
RATING_PROMPT = """You are a strict photo editor scoring a picture for a dating profile. Score the photograph only. Never comment on how attractive the person is, their body, age, race or size.
Address the person as "you". Mention only what is visible.
works: one short, specific sentence on what works in this picture.
distraction: the one thing that distracts most, in 2 to 6 words, or exactly "none".
Then score each from 1 to 10. Use the whole scale: 10 is as good as a professional would get, 7 is good, 5 is ordinary, 3 is poor, 1 is missing entirely.
face: how clearly the main person's face and eyes can be seen. 1 if nobody is there or they face away, 3 if tiny or the eyes are hidden.
light: how well the face is lit.
focus: how sharp the face is.
background: 10 clean or beautiful, 5 plain, 2 cluttered or ugly.
expression: how relaxed and friendly the expression is. 5 if neutral, 1 if it cannot be seen. Effort during sport is fine.
life: how much the picture shows about their life, such as a sport, a hobby or a place. 10 clearly shows one, 4 is only a face, 2 shows nothing."""


def rate(model, jpeg, runs=3):
    """Scores for one photo, each the middle of several opinions: a single answer from a small model can be far off."""
    got = []
    for attempt in range(runs + 2):
        try:
            got.append(chat(model, RATING_PROMPT, RATING, [jpeg], temperature=.2, limit=400, seed=attempt + 1))
        except BadAnswer:
            continue
        if len(got) == runs:
            break
    if not got:
        raise ModelError("The local model gave no usable scores. Try again.")
    out = {c: sorted(min(10, max(1, g[c])) for g in got)[len(got) // 2] for c in CRITERIA}
    near = min(got, key=lambda g: sum(abs(g[c] - out[c]) for c in CRITERIA))   # words from the most typical answer
    for k in ("works", "distraction"):
        t = re.sub(r"\s+", " ", near[k]).strip()
        out[k] = "" if t.lower().strip(".") in ("none", "n/a", "nothing") else t
    return out


CLICHES = re.compile(r"partner in crime|love to laugh|live life to the fullest|fluent in sarcasm|wanderlust|work hard,? play hard|"
                     r"good vibes|swipe right|looking for my|not here for|adventure awaits|my other half|foodie|#", re.I)
BIO = {"type": "object", "properties": {"options": {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "string"}}},
       "required": ["options"]}
TONES = {"dry": "dry and understated humour", "warm": "warm and direct", "playful": "light and playful", "plain": "short and matter-of-fact"}


def bios(model, facts: dict, hobbies: list[str], tone: str):
    """English only: small local models write many other languages badly, and a bad draft is worse than none."""
    lines = [f"- {label}: {facts[k].strip()}" for k, label in (
        ("job", "Work or studies"), ("city", "Lives in"), ("likes", "Likes and does"),
        ("quirk", "Something particular about me"), ("want", "Looking for")) if facts.get(k, "").strip()]
    if hobbies:
        lines.append("- Hobbies seen in my photos: " + ", ".join(hobbies))
    if not lines:
        raise ModelError("Fill in at least one thing about yourself first.")
    prompt = f"""Write three short Tinder bios for the person described below. They are written by that person, in first person, in English. Style: {TONES.get(tone, TONES['warm'])}.

Facts, and the only things you may say about them:
{chr(10).join(lines)}

How to write each one:
- Pick one or two facts and leave the rest out. Do not list everything.
- Keep each fact as it is. Never join two facts into a new claim, and never add a place, person, number, feeling or hobby that is not written above.
- 12 to 35 words, in plain sentences the way someone would say them out loud.
- Build the first bio around the most unusual fact. Build the second around what they do with their time. The third says what they are looking for, if that is given.
- The first bio ends with a short question to the reader that they could answer about themselves.
- No hashtags, emoji, slogans or cliches. Do not mention name, age or job title."""
    seen = []
    for attempt in range(3):
        for t in chat(model, prompt, BIO, temperature=.75 + .1 * attempt, limit=700)["options"]:
            t = re.sub(r"\s+", " ", t).strip().strip('"')
            if 20 <= len(t) <= config.MAX_BIO and not CLICHES.search(t) and t not in seen:
                seen.append(t)
        if len(seen) >= 3:
            break
    if not seen:
        raise ModelError("None of the drafts were good enough to show. Add a more specific fact and try again.")
    return seen[:3]
