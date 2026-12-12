"""Who is in the gallery, and which of them is you."""
import numpy as np

from . import clip

SAME = 0.42   # SFace calls two faces the same person above 0.363; stricter here to keep relatives out


def vec(b):
    return np.frombuffer(b, np.float32)


def false_faces(db):
    """(face ids, photo ids) where the face finder was fooled by a box, a car or a pattern.

    Two signs must agree: the landmark model found no face in a spot big enough for one, and the picture as a whole
    looks empty. Either alone is wrong too often: helmets, sunglasses and side views also defeat the landmark model.
    """
    rows = db.all("""SELECT f.id, f.photo_id, f.smile, f.h * 1280.0 * p.height / max(p.width, p.height) px, p.clip
                     FROM faces f JOIN photos p ON p.id=f.photo_id WHERE p.preview=1""")
    if not rows:
        return set(), set()
    empty = clip.nobody(np.stack([vec(r["clip"]) for r in rows]))
    bad = [r for r, e in zip(rows, empty) if e > .93 or (e > .6 and r["smile"] is None and r["px"] >= 36)]
    return {r["id"] for r in bad}, {r["photo_id"] for r in bad}


def centroids(db, ids=None, skip=()):
    rows = [r for r in db.all("SELECT id,cluster,emb FROM faces WHERE cluster IS NOT NULL") if r["id"] not in skip]
    groups = {}
    for r in rows:
        if ids is None or r["cluster"] in ids:
            groups.setdefault(r["cluster"], []).append(vec(r["emb"]))
    out = {}
    for c, v in groups.items():
        m = np.mean(v, 0)
        out[c] = m / (np.linalg.norm(m) + 1e-9)
    return out


def listing(db, me=(), limit=48):
    """People by number of photos, or by likeness to the ones already marked as you."""
    rows = db.all("""SELECT cluster, count(DISTINCT photo_id) n, min(p.taken) a, max(p.taken) b FROM faces f
                     JOIN photos p ON p.id=f.photo_id WHERE cluster IS NOT NULL AND p.preview=1
                     GROUP BY cluster ORDER BY n DESC""")
    fake, _ = false_faces(db)
    tally = {}
    for r in db.all("SELECT id,cluster FROM faces WHERE cluster IS NOT NULL"):
        t = tally.setdefault(r["cluster"], [0, 0])
        t[0] += r["id"] in fake
        t[1] += 1
    rows = [r for r in rows if r["cluster"] in me or tally[r["cluster"]][0] * 2 < tally[r["cluster"]][1]]
    rows = [dict(r) for r in rows if r["n"] >= 3 or r["cluster"] in me] or [dict(r) for r in rows]
    if me:
        C = centroids(db)
        mine = np.stack([C[c] for c in me if c in C]) if any(c in C for c in me) else None
        if mine is not None:
            for r in rows:
                r["like"] = float((mine @ C[r["cluster"]]).max())
            rows.sort(key=lambda r: (r["cluster"] not in me, -round(r["like"] > .3), -r["like"] if r["like"] > .3 else 0, -r["n"]))
    out = []
    for r in rows[:limit]:
        f = db.all("""SELECT f.id FROM faces f JOIN photos p ON p.id=f.photo_id WHERE cluster=? AND p.preview=1
                      ORDER BY (native>=110) DESC, abs(coalesce(yaw,45))/30 - det*4 - min(sharp,400)/400.0 LIMIT 24""", (r["cluster"],))
        f = [x for x in f if x["id"] not in fake] or f
        step = max(1, len(f) // 4)
        out.append({"id": r["cluster"], "photos": r["n"], "from": (r["a"] or "")[:4], "to": (r["b"] or "")[:4],
                    "faces": [x["id"] for x in f[::step]][:4], "maybe": bool(me) and r["cluster"] not in me and r.get("like", 0) > .3})
    return out


def my_faces(db, me, fake=()):
    """{photo_id: face row} for every photo you are in, using all faces and not only clustered ones."""
    if not me:
        return {}
    C = centroids(db, set(me), fake) or centroids(db, set(me))   # false faces must not shape what "you" look like
    if not C:
        return {}
    M = np.stack(list(C.values()))
    big = {r["cluster"] for r in db.all("SELECT cluster FROM faces WHERE cluster IS NOT NULL GROUP BY cluster HAVING count(*)>=5")}
    O = [v for c, v in centroids(db, big - set(C)).items()]
    O = np.stack(O) if O else np.zeros((1, M.shape[1]), np.float32)
    best = {}
    for r in db.all("SELECT * FROM faces"):
        e = vec(r["emb"])
        s = float((M @ e).max())
        if r["cluster"] in C:
            s = max(s, .5)
        elif s < SAME or float((O @ e).max()) > s:
            continue
        if r["photo_id"] not in best or s > best[r["photo_id"]][0]:
            best[r["photo_id"]] = (s, r)
    return {k: v[1] for k, v in best.items()}
