"""Score the chosen set out of 10, say what is missing, and find photos in the gallery that fix it.

The model only scores concrete things about one photo at a time (llm.rate). Everything about the set as a whole is
counted here, so the same set always gets the same score and every suggestion can be tested before it is made.
"""
import io
import json
from itertools import combinations

import numpy as np
from PIL import Image

from . import config, export
from .score import years_ago

VERSION = 1
WEIGHTS = {"face": .28, "light": .14, "focus": .14, "background": .16, "expression": .13, "life": .15}
# The most a photo can score when its worst basic (face, light or focus) is this bad.
CEILING = {1: 2, 2: 3.5, 3: 5, 4: 6, 5: 7.5}
# Quality weighs most: a varied set of middling photos is still a middling set.
PARTS = {"first": ("First photo", .25), "photos": ("Photo quality", .45), "variety": ("Variety", .15), "clear": ("Easy to recognise", .15)}
GAIN = .1   # suggest a swap only if it lifts the whole score by at least this much


def key(photo_hash, shot):
    """A score belongs to a photo and its framing, so reframing asks for a new one."""
    return f"v{VERSION}:{photo_hash}:{shot['fx']:.2f}:{shot['fy']:.2f}:{shot.get('zoom', 1):.2f}"


def framed_jpeg(pid, shot):
    with Image.open(config.PREVIEWS / f"{pid}.jpg") as im:
        c = im.convert("RGB").crop(tuple(round(v) for v in export.crop_box(*im.size, shot["fx"], shot["fy"], shot.get("zoom", 1))))
    buf = io.BytesIO()
    c.save(buf, "JPEG", quality=88)
    return buf.getvalue()


def plain_shot(item):
    fx, fy = export.default_focus(item["face"], item["w"], item["h"])
    return {"id": item["id"], "fx": fx, "fy": fy, "zoom": 1}


def photo_score(s, item):
    s = dict(s)
    if "sunglasses" in item["bad"]:
        s["face"] = min(s["face"], 6)
    base = sum(s[k] * w for k, w in WEIGHTS.items())
    return round(max(1, min(base, CEILING.get(min(s["face"], s["light"], s["focus"]), 10))), 1)


def is_old(i):
    y = years_ago(i["_t"])
    return y is not None and y > 3


def shows_you(i, s):
    return not i["others"] and s["face"] >= 7 and "sunglasses" not in i["bad"]


def has(kind, i):
    return {"close": i["role"] == "close", "full": i["full"], "doing": i["role"] == "doing",
            "place": i["out"], "people": i["others"] > 0}[kind]


def alike(items):
    """Pairs that repeat each other: the same day, or nearly the same picture."""
    return [(a, b) for a in range(len(items)) for b in range(a + 1, len(items))
            if (items[a]["taken"] and items[a]["taken"] == items[b]["taken"]) or float(items[a]["_emb"] @ items[b]["_emb"]) > .9]


def listed(ns):
    return f"Photo {ns[0]} is" if len(ns) == 1 else f"Photos {', '.join(map(str, ns[:-1]))} and {ns[-1]} are"


def ten(v):
    return float(np.clip(v, 1, 10))


def judge(items, scores):
    """items and scores in profile order. Returns the overall score and its parts, with the reason for each."""
    n = len(items)
    each = [photo_score(s, i) for s, i in zip(scores, items)]
    parts = {}

    first, why = each[0], "It opens well: your face is clear and you are alone in it."
    if items[0]["others"]:
        first, why = min(first, 5), "Somebody else is in it, so people cannot tell which one is you."
    elif "sunglasses" in items[0]["bad"]:
        first, why = min(first, 5), "Sunglasses hide your eyes in the one photo everybody sees."
    elif scores[0]["face"] < 7:
        first, why = min(first, 5), "Your face is hard to see in the one photo everybody sees."
    elif first < 7:
        why = "Your face is clear, but the photo itself could be stronger."
    parts["first"] = (first, why)

    low = min(range(n), key=lambda k: each[k])
    weak = [k + 1 for k in range(n) if each[k] == each[low]]
    why = f"The average is {np.mean(each):.1f}. " + (f"{listed(weak)} the weakest with {each[low]:.1f}." if each[low] < 6.5 else "None of them is weak.")
    parts["photos"] = (.75 * float(np.mean(each)) + .25 * each[low], why)

    v, missing = 10.0, []
    for kind, cost, name in (("close", 2.5, "a clear face photo"), ("full", 2.5, "a full-length photo"),
                             ("doing", 2, "a photo of you doing something"), ("place", 1.5, "a photo outdoors or somewhere new"), ("people", .5, "a photo with friends")):
        if not any(has(kind, i) for i in items):
            v -= cost
            missing.append(name)
    pairs = alike(items)
    v -= min(3, 1.0 * len(pairs))
    said = ([f"Missing {', '.join(missing[:-1]) + ' and ' + missing[-1] if len(missing) > 1 else missing[0]}."] if missing else [])
    said += [f"Photos {pairs[0][0] + 1} and {pairs[0][1] + 1} are from the same day or look alike."] if pairs else []
    parts["variety"] = (v, " ".join(said) or "It shows your face, all of you, and what you do.")

    clear = sum(shows_you(i, s) for i, s in zip(items, scores))
    shades, crowd, old = (sum(f) for f in zip(*[("sunglasses" in i["bad"], i["others"] > 0, is_old(i)) for i in items]))
    c = {0: 2, 1: 5, 2: 7.5, 3: 9}.get(clear, 10)
    if clear < n / 2:
        c = min(c, 8)
    why = [f"{clear or 'None'} of {n} show{'s' if clear == 1 else ''} you alone with your eyes visible."]
    if shades > max(1, n / 4):
        c -= 1.5
        why.append(f"{shades} have sunglasses.")
    if crowd > max(1, n / 3):
        c -= 1.5
        why.append(f"{crowd} have other people in them.")
    if old > n / 4:
        c -= 1.5
        why.append(f"{old} {'is' if old == 1 else 'are'} more than three years old.")
    parts["clear"] = (c, " ".join(why))

    overall = sum(ten(parts[k][0]) * w for k, (_, w) in PARTS.items())
    if n < 4:
        overall -= 1.5
    return {"overall": round(ten(overall), 1), "each": each, "pairs": pairs, "shades": shades, "crowd": crowd, "old": old,
            "parts": [{"key": k, "title": t, "score": round(ten(parts[k][0]), 1), "why": parts[k][1]} for k, (t, _) in PARTS.items()]}


def tips(item, s, shot, zoomed_face):
    """What to do about the lowest scores of one photo. At most two, worst first."""
    out, d = [], s.get("distraction", "").rstrip(".").lower()
    if "sunglasses" in item["bad"]:
        out.append((s["face"] - 3, "Sunglasses hide your eyes. One photo with them is fine, more makes you hard to recognise."))
    elif s["face"] <= 5:
        small = zoomed_face < .13
        roomy = small and item["face"][3] * item["h"] * 1.0 > 220 and shot.get("zoom", 1) < 2.2
        out.append((s["face"], "Your face is small. Zoom in with the slider under the preview." if roomy
                    else "Your face is hard to see. Swap it, or keep it for what it shows and never as the first photo."))
    if s["light"] <= 5:
        out.append((s["light"], "Your face is badly lit. Next time turn towards a window, or stand in open shade outdoors."))
    if s["focus"] <= 5:
        out.append((s["focus"], "Your face is not sharp, and that cannot be edited back. Look for another take in Details."))
    if s["background"] <= 4:
        what = f" ({d})" if d and d != "none" and "background" not in d else ""
        out.append((s["background"] + 1, f"The background pulls attention away{what}. Zoom in closer, or pick a plainer one."))
    if s["expression"] <= 3 and item["role"] not in ("doing", "people"):
        out.append((s["expression"] + 2, "You look tense or blank here. Photos taken mid-conversation usually come out warmer."))
    if item["others"] >= 4:
        out.append((3, "Too many people to spot you quickly. Two or three friends work better."))
    if is_old(item):
        out.append((4, "More than three years old. Make sure you still look like this."))
    return [t for _, t in sorted(out, key=lambda x: x[0])[:2]]


# need: (title, advice when the gallery has nothing, which photos could help)
NEEDS = {
    "first": ("Start with a stronger first photo", "Ask someone to take a photo of your head and shoulders near a window or in open shade, eyes to the camera, plain background.",
              lambda i: i["lead"]),
    "clear": ("Show your eyes more often", "Take a few photos without sunglasses, alone, facing the camera.", lambda i: i["role"] in ("close", "place", "casual", "full") and not i["others"] and i["face"][3] >= .09),
    "full": ("Add a full-length photo", "Have someone step back until your shoes are in the picture. Outdoors and standing is enough.", lambda i: i["full"] and not i["others"]),
    "doing": ("Show something you do", "Ask someone to take a photo while you are busy with a hobby, not posing with the gear afterwards.", lambda i: i["role"] == "doing"),
    "place": ("Show yourself out somewhere", "The next time you go somewhere you like, get one photo with both you and the view in it.", lambda i: i["out"] and not i["others"]),
    "people": ("Add one photo with friends", "One relaxed photo with two or three friends is plenty.", lambda i: 0 < i["others"] <= 3),
    "weak": ("Replace the weakest photo", "Leave it out. A shorter set without it is better than keeping it.", lambda i: not i["others"]),
    "alike": ("Break up photos that repeat each other", "Keep the better one of the two and drop the other.", lambda i: not i["others"]),
    "recent": ("Use more recent photos", "Take a handful of new photos this month so people meet the person they saw.", lambda i: not i["others"] and i["_t"] and years_ago(i["_t"]) < 2),
    "more": ("Add more photos", "Four to six good photos give people enough to go on.", lambda i: not i["others"]),
}


def needs(items, scores, v):
    """What is lacking, most important first."""
    part = {p["key"]: p["score"] for p in v["parts"]}
    n, out = len(items), []
    if part["first"] < 8.5:
        out.append("first")
    if part["clear"] < 7.5:
        out.append("clear")
    out += [k for k in ("full", "doing", "place") if not any(has(k, i) for i in items)]
    if n < 4:
        out.append("more")
    if min(v["each"]) < 6.5:
        out.append("weak")
    if v["pairs"]:
        out.append("alike")
    if v["old"] > n / 4:
        out.append("recent")
    if n >= 5 and not any(has("people", i) for i in items):
        out.append("people")
    return out


def candidates(need, items, pool, count=4):
    """The strongest photos in the gallery that could meet a need, not yet knowing what the model thinks of them."""
    used, days = {i["id"] for i in items}, {i["taken"] for i in items if i["taken"]}
    clean = lambda i: not ({"sunglasses", "mirror selfie", "a child may be in the photo", "messy background", "face filter", "face is cut off"} & set(i["bad"]))
    good = [i for i in pool if i["id"] not in used and i["take_of"] is None and clean(i) and NEEDS[need][2](i) and (need == "first" or i["taken"] not in days)]
    return sorted(good, key=lambda i: -(i["lead_score"] if need == "first" else i["score"]))[:count]


def best_swap(need, c, cs, items, scores, now):
    """Try the photo in every place it could take. Returns the best result, or None if it does not help."""
    n, tries = len(items), []
    if n < config.MAX_PHOTOS and (need == "more" or n < 6):
        tries.append((None, items + [c], scores + [cs]) if need != "first" else (None, [c] + items, [cs] + scores))
    each = [photo_score(s, i) for s, i in zip(scores, items)]
    for k in range(n):
        if need == "weak" and each[k] > min(each):
            continue   # it says "replace the weakest", so it may only replace that one
        if need == "first":
            tries.append((k, [c] + items[:k] + items[k + 1:], [cs] + scores[:k] + scores[k + 1:]))
        elif k or need == "weak":
            tries.append((k, items[:k] + [c] + items[k + 1:], scores[:k] + [cs] + scores[k + 1:]))
    if not tries:
        return None
    # Between equal results prefer losing the weaker photo.
    k, a, b = max(tries, key=lambda t: (judge(t[1], t[2])["overall"], -(each[t[0]] if t[0] is not None else 0)))
    after = judge(a, b)["overall"]
    return {"id": c["id"], "replaces": None if k is None else k + 1, "first": need == "first", "after": after} if after >= now + GAIN else None


def best_subset(items, scores, count):
    """Places of the `count` photos that score highest together, in their current order."""
    keep = max(combinations(range(len(items)), count), key=lambda c: judge([items[k] for k in c], [scores[k] for k in c])["overall"])
    return list(keep)


def summary(v):
    parts = sorted(v["parts"], key=lambda p: p["score"])
    lo, hi = parts[0], parts[-1]
    say = {"first": "the first photo", "photos": "the quality of the photos", "variety": "variety", "clear": "how easy it is to recognise you"}
    if lo["score"] >= 8:
        return "Strong all round. Change things only if you want to."
    return f"Its best side is {say[hi['key']]}. What holds it back most is {say[lo['key']]}."


def verdict(shots, by, pool, scored):
    """Everything the page shows. `scored(id, shot)` returns the model's scores for a framed photo, or None."""
    items, shots = [by[s["id"]] for s in shots if s["id"] in by], [s for s in shots if s["id"] in by]
    scores = [scored(s["id"], s) for s in shots]
    missing = sum(s is None for s in scores)
    if not items or missing:
        return {"ready": False, "missing": missing, "rated": len(items) - missing}
    v = judge(items, scores)
    out = []
    for need in needs(items, scores, v):
        options = [(c, scored(c["id"], plain_shot(c))) for c in candidates(need, items, pool)]
        found = [r for c, cs in options if cs and (r := best_swap(need, c, cs, items, scores, v["overall"]))]
        if need == "first":   # a better opener may already be in the set
            for k in range(1, len(items)):
                after = judge([items[k]] + items[:k] + items[k + 1:], [scores[k]] + scores[:k] + scores[k + 1:])["overall"]
                if after >= v["overall"] + GAIN:
                    found.append({"id": items[k]["id"], "move": k + 1, "replaces": None, "first": True, "after": after})
        if need in ("weak", "alike") and len(items) > 4:   # sometimes the fix is one photo fewer
            k = min(v["pairs"][0] if need == "alike" else range(len(items)), key=lambda k: v["each"][k])
            after = judge(items[:k] + items[k + 1:], scores[:k] + scores[k + 1:])["overall"]
            if after >= v["overall"] + GAIN:
                found.append({"id": items[k]["id"], "drop": k + 1, "replaces": None, "first": False, "after": after})
        found.sort(key=lambda r: -r["after"])
        if need == "first" and not found and v["parts"][0]["score"] >= 7:
            continue   # already good, and nothing better to offer
        title, advice, _ = NEEDS[need]
        out.append({"key": need, "title": title, "advice": advice, "options": found[:4], "unseen": sum(cs is None for _, cs in options)})
    out.sort(key=lambda n: -(n["options"][0]["after"] if n["options"] else 0))
    rows = []
    for i, s, shot, e in zip(items, scores, shots, v["each"]):
        box = export.crop_box(i["w"], i["h"], shot["fx"], shot["fy"], shot.get("zoom", 1))
        rows.append({"id": i["id"], "score": e, "works": s["works"][:1].upper() + s["works"][1:], "tips": tips(i, s, shot, i["face"][3] * i["h"] / (box[3] - box[1]))})
    return {"ready": True, "missing": 0, "overall": v["overall"], "summary": summary(v), "parts": v["parts"], "needs": out, "photos": rows}


class Scores:
    """The model's scores, kept on disk so nothing is asked twice."""

    def __init__(self, db):
        self.db = db
        self.hash = {r["id"]: r["hash"] for r in db.all("SELECT id,hash FROM photos WHERE preview=1")}
        self.known = {r["key"]: json.loads(r["data"]) for r in db.all("SELECT key,data FROM ratings")}

    def __call__(self, pid, shot):
        return self.known.get(key(self.hash.get(pid, ""), shot))

    def add(self, pid, shot, model, data):
        k = key(self.hash[pid], shot)
        self.known[k] = data
        self.db.run("INSERT OR REPLACE INTO ratings VALUES(?,?,?)", (k, model, json.dumps(data, ensure_ascii=False)))
