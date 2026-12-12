"""Turn measurements into a ranking, reasons a person can read, and a varied set of photos."""
import json
from datetime import datetime

import numpy as np

from .clip import describe
from .people import false_faces, my_faces

ROLES = {"close": "Clear face", "full": "Full length", "doing": "Doing something", "place": "Out somewhere",
         "people": "With people", "casual": "Everyday"}
# How much the first, second, third... photo of each kind is worth to the set.
WORTH = {"close": [.20, -.05, -.2], "full": [.18, .04, -.1], "doing": [.20, .10, 0], "place": [.20, .05, -.05],
         "people": [.10, -.35, -1], "casual": [.03, 0, -.1]}


def ramp(v, lo, hi):
    return float(np.clip((v - lo) / (hi - lo), 0, 1))


def years_ago(taken, now=None):
    return None if not taken else max(0, ((now or datetime.now()) - datetime.fromisoformat(taken)).days / 365.25)


def recency(y):
    if y is None:
        return .72
    return float(np.interp(y, [0, 1, 2, 3, 5, 8], [1, .98, .92, .82, .55, .35]))


def build(db, left_out=None, use_reviews=True):
    """Score every photo you are in. Returns a list of dicts, best first.

    Photos you chose never to see are skipped. Photos that look empty are too, and are appended to `left_out`.
    """
    me = db.get("me", [])
    fake, empty = false_faces(db)
    mine = my_faces(db, me, fake)
    if not mine:
        return []
    photos = {r["id"]: r for r in db.all("SELECT * FROM photos WHERE preview=1") if r["id"] in mine}
    said = {r["hash"]: 1 for r in db.all("SELECT hash FROM stars")}   # a favourite is never left out automatically
    said.update({r["hash"]: r["show"] for r in db.all("SELECT * FROM choices")})
    saved = db.get("profile", {})
    picked = set() if saved.get("auto", True) else {p["id"] for p in saved.get("photos", [])}
    for i, p in list(photos.items()):
        say = said.get(p["hash"])
        if say == 0 or (say is None and i in empty and mine[i]["id"] in fake and i not in picked):
            if say is None and left_out is not None:
                left_out.append(i)
            del photos[i]
    ids = [i for i in photos if mine[i]["h"] >= .03]
    if not ids:
        return []
    embs = np.stack([np.frombuffer(photos[i]["clip"], np.float32) for i in ids])
    seen = describe(embs)
    faces = {}
    for r in db.all("SELECT photo_id,id,x,y,w,h FROM faces"):
        faces.setdefault(r["photo_id"], []).append(r)
    reviews = {r["photo_id"]: json.loads(r["data"]) for r in db.all("SELECT photo_id,data FROM reviews")} if use_reviews else {}
    logs = np.log([mine[i]["sharp"] + 1 for i in ids])
    s_lo, s_hi = np.percentile(logs, [10, 85]) if len(ids) > 12 else (np.log(30), np.log(500))
    aes = np.array([photos[i]["aesthetic"] for i in ids])
    rank = aes.argsort().argsort() / max(1, len(ids) - 1) if len(ids) > 12 else np.clip((aes - 4) / 2.5, 0, 1)
    out = []
    for k, i in enumerate(ids):
        p, f, z = photos[i], mine[i], seen[k]
        if z["junk"] > .6 or z["nude"] > .85:
            continue
        near = [o for o in faces[i] if o["id"] != f["id"] and o["h"] >= .45 * f["h"]]
        bigger = any(o["h"] > 1.3 * f["h"] for o in near)
        item = {"id": i, "taken": (p["taken"] or "")[:10] or None, "w": p["width"], "h": p["height"],
                "face": [f["x"], f["y"], f["w"], f["h"]], "others": len(near), "_emb": embs[k], "_t": p["taken"],
                "scene_text": z["scene_text"], "hidden_flags": z}
        good, bad = [], []
        sharp = ramp(np.log(f["sharp"] + 1), s_lo, max(s_hi, s_lo + .5))
        native = ramp(f["native"], 80, 260)
        eyes = 1 - ramp(f["blink"], .4, .7) if f["blink"] is not None else .55
        smile = min(1, (f["smile"] or 0) * 1.3)
        front = 1 - ramp(abs(f["yaw"] or 0), 18, 60)
        light = min(ramp(f["lum"], 45, 100), 1 - ramp(f["lum"], 200, 245))
        base = .20 * sharp + .08 * native + .12 * eyes + .12 * smile + .10 * front + .12 * light + .26 * float(rank[k])
        mult = 1.0
        if sharp > .7 and native > .5: good.append("face is sharp")
        if sharp < .15: bad.append("face is soft")
        if eyes < .4: bad.append("eyes look closed"); mult *= .8
        if smile > .5: good.append("smiling")
        if front > .9 and (f["away"] is None or f["away"] < .35) and eyes > .6: good.append("looking at the camera")
        if light > .9: good.append("good light on your face")
        if light < .35: bad.append("dark face" if f["lum"] < 100 else "washed-out face")
        if rank[k] > .85: good.append("strong composition")
        edge = f["x"] < .005 or f["y"] < .005 or f["x"] + f["w"] > .995 or f["y"] + f["h"] > .995
        if edge: bad.append("face is cut off"); mult *= .7
        if bigger: bad.append("someone else stands out more"); mult *= .6
        if len(near) >= 4: bad.append("big group, hard to find you"); mult *= .7

        r = reviews.get(i)
        shades = r["sunglasses"] if r else z["shades"] > .85
        mirror = r["mirror_selfie"] if r else z["mirror"] > .85
        child = (r["child_visible"] if r else False) or z["child"] > .9
        if r and r["is_screenshot_or_document"] and z["junk"] > .25 and said.get(p["hash"]) != 1:
            if left_out is not None:
                left_out.append(i)
            continue
        if shades: bad.append("sunglasses"); mult *= .85
        if mirror: bad.append("mirror selfie"); mult *= .75
        if z["filter"] > .9: bad.append("face filter"); mult *= .5
        if child: bad.append("a child may be in the photo"); mult *= .35
        if r and r["messy_background"]: bad.append("messy background"); mult *= .88
        y = years_ago(p["taken"])
        if y is not None and y > 3: bad.append(f"{y:.0f} years old")
        if y is None: bad.append("no date, check it is recent")
        mult *= recency(y)

        fh = f["h"]
        if near: role = "people"
        # A face that fills the frame, or a mirror selfie in gym clothes, does not show you doing anything.
        elif z["scene"] == "doing" and z["scene_p"] > .6 and fh < .2 and not mirror: role = "doing"
        elif fh < .085 and not (z["scene"] == "place" and z["scene_p"] > .7): role = "full"
        elif z["scene"] == "place" and z["scene_p"] > .5: role = "place"
        elif fh >= .12 and front > .4: role = "close"
        else: role = "casual"
        if r and not near:
            # The small model is good at plain yes/no facts, less so at judging, so combine it with measurements.
            if not r["just_posing"] and not mirror and (r["hobby"] or z["scene"] == "doing"): role = "doing"
            elif r["knees_or_feet_visible"] and fh < .14: role = "place" if r["outdoors"] and z["scene"] == "place" else "full"
            elif fh >= .12 and front > .4: role = "close"
            elif r["outdoors"]: role = "place"
            else: role = "casual"
        item["role"] = role
        item["lead"] = bool(not near and .10 <= fh <= .6 and front > .5 and eyes > .5 and not shades and not mirror and not edge
                            and sharp > .25 and light > .4)
        item["score"] = round(base * mult, 4)
        item["lead_score"] = base * mult * (1 + .35 * smile + .25 * front + .15 * (native > .5)) if item["lead"] else 0
        item["good"], item["bad"] = good[:4], bad
        item["caption"] = r["caption"] if r else None
        item["hobby"] = r.get("hobby") if r else None
        item["reviewed"] = bool(r)
        item["full"] = role == "full" or bool(r and r["knees_or_feet_visible"])
        item["out"] = role == "place" or bool(r and r["outdoors"])
        out.append(item)
    out.sort(key=lambda o: -o["score"])
    group_takes(out)
    return out


MARKS = ("sunglasses", "mirror selfie", "a child may be in the photo", "messy background")


def second_look(items, before, reviewed):
    """What the second look changed, worked out by scoring with and without it.

    Adds item["second"] = {"found", "was"} to every reviewed photo and returns the totals.
    """
    old = {i["id"]: i for i in before}
    out = {"looked": 0, "changed": 0, "rows": 0, "found": {}, "dropped": 0}
    here = {i["id"] for i in items}
    out["dropped"] = sum(1 for i in reviewed if i in old and i not in here)
    for i in items:
        if i["id"] not in reviewed or i["id"] not in old:
            continue
        was = old[i["id"]]
        found = [b for b in i["bad"] if b in MARKS and b not in was["bad"]]
        moved = was["role"] if was["role"] != i["role"] else None
        i["second"] = {"found": found, "was": moved}
        out["looked"] += 1
        out["rows"] += bool(moved)
        out["changed"] += bool(found or moved or set(was["bad"]) != set(i["bad"]))
        for f in found:
            out["found"][f] = out["found"].get(f, 0) + 1
    out["changed"] += out["dropped"]
    out["looked"] += out["dropped"]
    return out


def group_takes(items):
    """Same moment shot several times: keep the best as the face of the group."""
    if not items:
        return
    heads, H = [], np.empty((len(items), len(items[0]["_emb"])), np.float32)
    T = np.full(len(items), np.nan)
    for it in items:   # best first, so a head is always the best take
        t = datetime.fromisoformat(it["_t"]).timestamp() if it["_t"] else np.nan
        n = len(heads)
        sims = H[:n] @ it["_emb"]
        with np.errstate(invalid="ignore"):
            same = np.flatnonzero((sims > .965) | ((np.abs(T[:n] - t) < 900) & (sims > .86)))
        if len(same):
            it["take_of"] = heads[same[0]]["id"]
            heads[same[0]]["takes"].append(it["id"])
        else:
            it["take_of"], it["takes"] = None, []
            H[n], T[n] = it["_emb"], t
            heads.append(it)


def choose(items, count=6, keep=()):
    """Greedy set building: each pick adds quality plus variety. `keep` stays in, in order."""
    heads = [i for i in items if not i.get("take_of")]
    by_id = {i["id"]: i for i in items}
    picked = [by_id[k] for k in keep if k in by_id]
    if not picked and heads:
        leads = [i for i in heads if i["lead"]]
        picked = [max(leads, key=lambda i: i["lead_score"]) if leads else heads[0]]
    n_role = {}
    for p in picked:
        n_role[p["role"]] = n_role.get(p["role"], 0) + 1
    while len(picked) < count:
        taken = {p["id"] for p in picked} | {p.get("take_of") for p in picked}

        def gain(i):
            sims = [float(i["_emb"] @ p["_emb"]) for p in picked]
            same_day = sum(1 for p in picked if i["taken"] and p["taken"] == i["taken"])
            w = WORTH[i["role"]]
            return (i["score"] + w[min(n_role.get(i["role"], 0), len(w) - 1)]
                    - 1.3 * max(0, (max(sims) if sims else 0) - .72) - .12 * same_day)

        pool = [i for i in heads if i["id"] not in taken]
        if not pool:
            break
        best = max(pool, key=gain)
        if best["score"] < .15:
            break
        picked.append(best)
        n_role[best["role"]] = n_role.get(best["role"], 0) + 1
    if keep:
        return [p["id"] for p in picked]
    # Open with the clearest face, then show range. A group photo never comes before people know who you are.
    first, rest = picked[:1], picked[1:]
    early = ["full", "doing", "place"]
    rest.sort(key=lambda p: (early.index(p["role"]) if p["role"] in early else 3, -p["score"]))
    seen, spread, again = set(), [], []
    for p in rest:
        (again if p["role"] in seen else spread).append(p)
        seen.add(p["role"])
    order = first + spread + again
    group = [p for p in order if p["role"] == "people"]
    order = [p for p in order if p["role"] != "people"]
    at = min(3, len(order))
    return [p["id"] for p in order[:at] + group + order[at:]]
