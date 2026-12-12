"""The local web app. Listens on this computer only."""
import fcntl
import json
import shutil
import socket
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import config, export as ex, llm, people, rating, scan as sc, score

STATIC = Path(__file__).parent / "static"
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])


@app.middleware("http")
async def only_this_page(req: Request, call_next):
    """Other websites open in the same browser must not read photos or press buttons here."""
    site = req.headers.get("sec-fetch-site", "none")
    if site not in ("same-origin", "none") or (req.method != "GET" and req.headers.get("x-bestfoot") != "1"):
        return JSONResponse({"detail": "Refused: not a request from the Bestfoot page."}, 403)
    res = await call_next(req)
    res.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    res.headers["X-Frame-Options"] = "DENY"
    res.headers["Referrer-Policy"] = "no-referrer"
    res.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'"
    if not req.url.path.startswith("/img"):
        res.headers["Cache-Control"] = "no-store"
    return res


class Job:
    """At most one long task at a time, with progress the page can poll."""

    def __init__(self):
        self.lock = threading.Lock()
        self.info, self.cancelled, self.thread = {"kind": None}, False, None

    @property
    def busy(self):
        return self.thread is not None and self.thread.is_alive()

    def update(self, **kw):
        self.info.update(kw)

    def start(self, kind, fn):
        with self.lock:
            if self.busy:
                raise HTTPException(409, "Something is already running. Wait for it or stop it first.")
            self.cancelled, self.info = False, {"kind": kind, "started": time.time()}
            self.thread = threading.Thread(target=self._run, args=(fn,), daemon=True)
            self.thread.start()

    def _run(self, fn):
        try:
            fn(self)
            self.update(stage="Done", finished=True)
        except sc.Cancelled:
            self.update(stage="Stopped", stopped=True)
        except llm.ModelError as e:
            self.update(stage="Failed", error=str(e))
        except Exception as e:
            traceback.print_exc()
            self.update(stage="Failed", error=f"{type(e).__name__}: {e}")


class Library:
    """Scores are cheap to rebuild but not free, so keep the last result until something changes."""

    def __init__(self, db):
        self.db, self.items, self.left_out, self.second, self.lock = db, None, [], None, threading.Lock()

    def get(self):
        with self.lock:
            if self.items is None:
                self.left_out = []
                items = score.build(self.db, self.left_out)
                reviewed = {r["photo_id"] for r in self.db.all("SELECT photo_id FROM reviews")}
                self.second = score.second_look(items, score.build(self.db, use_reviews=False), reviewed) if reviewed else None
                if self.second:
                    self.second["waiting"] = sum(i not in reviewed for i in shortlist(items))
                self.items = items
            return self.items

    def stale(self):
        with self.lock:
            self.items = None


job = Job()
db = lib = None


def setup():
    global db, lib
    if db is None:
        from .db import DB
        db = DB()
        lib = Library(db)


def profile():
    p = {"photos": [], "bio": "", "count": 6, "facts": {}, "hobbies": [], "tone": "warm", "auto": True}
    p.update(db.get("profile", {}))
    p["count"] = min(p["count"], config.MAX_PHOTOS)
    return p


def with_focus(i, old=None):
    if old:
        return old
    fx, fy = ex.default_focus(i["face"], i["w"], i["h"])
    return {"id": i["id"], "fx": fx, "fy": fy, "zoom": 1}


def autopick(keep=()):
    p = profile()
    p["auto"] = p["auto"] or not keep   # topping up a set arranged by hand does not make it automatic
    old = {x["id"]: x for x in p["photos"]}
    items = lib.get()
    by = {i["id"]: i for i in items}
    p["photos"] = [with_focus(by[i], old.get(i)) for i in score.choose(items, p["count"], keep)]
    db.set("profile", p)


@app.get("/api/state")
def state():
    one = lambda q: db.one(q)[0]
    p = profile()
    return {
        "job": {**job.info, "busy": job.busy}, "roots": db.get("roots", config.DEFAULT_ROOTS),
        "files": one("SELECT count(*) FROM files"), "photos": one("SELECT count(*) FROM photos"),
        "skipped": one("SELECT count(*) FROM files WHERE photo_id IS NULL"),
        "with_faces": one("SELECT count(*) FROM photos WHERE preview=1"),
        "epoch": db.get("epoch", 0), "me": db.get("me", []), "profile": p, "reviewed": one("SELECT count(*) FROM reviews"),
        "limits": {"photos": config.MAX_PHOTOS, "bio": config.MAX_BIO}}


@app.get("/api/models")
def models():
    return {"models": [{"name": n, "vision": v} for n, v in llm.local_models()]}


class Roots(BaseModel):
    roots: list[str]


@app.post("/api/scan")
def start_scan(r: Roots):
    roots = [str(Path(x.strip()).expanduser()) for x in r.roots if x.strip()]
    missing = [x for x in roots if not Path(x).is_dir()]
    if not roots or missing:
        raise HTTPException(400, f"No such folder: {', '.join(missing)}" if missing else "Add at least one folder.")
    db.set("roots", roots)
    job.start("scan", lambda j: scan_and_group(j, roots))
    return {"ok": True}


def scan_and_group(j, roots):
    with open(config.DATA / "scan.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError("another Bestfoot window or terminal is already scanning") from None
        _scan_and_group(j, roots)


def _scan_and_group(j, roots):
    me = db.get("me", [])
    anchors = people.centroids(db, set(me)) if me else {}
    sc.scan(db, roots, j)
    if anchors:   # group numbers change after every scan, so find "you" again by likeness
        new = people.centroids(db)
        db.set("me", [c for c, v in new.items() if max(float(v @ a) for a in anchors.values()) > .7])
    db.set("epoch", int(time.time()))   # part of image addresses, so the browser never shows a stale one
    lib.stale()


@app.post("/api/stop")
def stop():
    job.cancelled = True
    return {"ok": True}


@app.get("/api/people")
def get_people():
    return {"people": people.listing(db, db.get("me", []))}


class Me(BaseModel):
    ids: list[int]


@app.post("/api/me")
def set_me(m: Me):
    if job.busy and job.info["kind"] == "scan":
        raise HTTPException(409, "Faces are still being grouped. Wait for the scan to finish.")
    db.set("me", sorted(set(m.ids)))
    lib.stale()
    return {"people": people.listing(db, m.ids)}


@app.get("/api/photos")
def photos():
    items = lib.get()
    stars = starred()
    alive = {i["id"] for i in items}
    p = profile()
    if any(x["id"] not in alive for x in p["photos"]):
        p["photos"] = [x for x in p["photos"] if x["id"] in alive]
        db.set("profile", p)
    if not p["photos"] and items:
        autopick()
    return {"roles": score.ROLES, "profile": profile(), "mine": len(items), "hidden": hidden(), "second": lib.second,
            "photos": [{**{k: v for k, v in i.items() if k[0] != "_" and k != "hidden_flags"}, "star": stars.get(i["id"])} for i in items]}


def hidden():
    """What is being kept from you and why: you said so, or nobody seems to be in it."""
    size = lambda r, why: {"id": r["id"], "w": r["width"], "h": r["height"], "taken": (r["taken"] or "")[:10] or None, "why": why}
    out = [size(r, "you") for r in db.all("SELECT p.* FROM photos p JOIN choices c ON c.hash=p.hash WHERE c.show=0 AND p.preview=1 ORDER BY p.taken DESC")]
    return out + [size(db.one("SELECT * FROM photos WHERE id=?", (i,)), "empty") for i in lib.left_out]


def starred():
    """{photo id: when it was starred}"""
    return {r["id"]: r["at"] for r in db.all("SELECT p.id, s.at FROM stars s JOIN photos p ON p.hash=s.hash")}


class Star(BaseModel):
    id: int
    on: bool


@app.post("/api/star")
def star(s: Star):
    row = db.one("SELECT hash FROM photos WHERE id=?", (s.id,))
    if row is None:
        raise HTTPException(404, "That photo is no longer in the gallery.")
    if s.on:
        db.run("INSERT OR IGNORE INTO stars VALUES(?,?)", (row["hash"], time.time()))
    else:
        db.run("DELETE FROM stars WHERE hash=?", (row["hash"],))
    return {"star": starred().get(s.id)}


class Hide(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=5000)
    takes: bool = False   # also the other shots of the same moment, or the next one would just take its place


def choose_visibility(ids, show):
    db.many("INSERT INTO choices SELECT hash,? FROM photos WHERE id=? ON CONFLICT(hash) DO UPDATE SET show=excluded.show", [(show, i) for i in ids])
    lib.stale()


@app.post("/api/hide")
def hide(h: Hide):
    ids = set(h.ids)
    if h.takes:
        stars = starred()
        for i in lib.get():
            if i["take_of"] in ids and i["id"] not in stars:   # a favourite only goes when it is crossed out itself
                ids.add(i["id"])
    choose_visibility(ids, 0)
    p = profile()
    if any(x["id"] in ids for x in p["photos"]):
        if p["auto"]:
            autopick()
        else:
            p["photos"] = [x for x in p["photos"] if x["id"] not in ids]
            p["count"] = max(2, len(p["photos"]))
            db.set("profile", p)
    return {"hidden": sorted(ids)}


@app.post("/api/unhide")
def unhide(h: Hide):
    choose_visibility(h.ids, 1)
    return {"ok": True}


class Auto(BaseModel):
    count: int = Field(ge=2, le=99)
    keep: list[int] = []


@app.post("/api/autopick")
def auto(a: Auto):
    p = profile()
    p["count"] = min(a.count, config.MAX_PHOTOS)
    db.set("profile", p)
    autopick(a.keep)
    return {"profile": profile()}


def shortlist(items, per_role=12, total=70):
    heads = [i for i in items if not i["take_of"]]
    chosen, per = {}, {}
    for i in sorted((i for i in heads if i["lead"]), key=lambda i: -i["lead_score"])[:15]:
        chosen[i["id"]] = i
    for i in heads:
        if per.get(i["role"], 0) < per_role:
            per[i["role"]] = per.get(i["role"], 0) + 1
            chosen[i["id"]] = i
    return list(chosen)[:total]


class Model(BaseModel):
    model: str


@app.post("/api/review")
def start_review(m: Model):
    if (m.model, True) not in llm.local_models():
        raise HTTPException(400, "That model is not on this computer or cannot look at pictures.")

    def work(j):
        done = {r["photo_id"] for r in db.all("SELECT photo_id FROM reviews")}
        # Two rounds: demoting weak photos brings new ones into the shortlist.
        for round_ in (1, 2):
            todo = [i for i in shortlist(lib.get()) if i not in done]
            j.update(stage="Taking a second look" if round_ == 1 else "Checking the replacements", done=0, total=len(todo), started=time.time())
            for n, i in enumerate(todo, 1):
                if j.cancelled:
                    lib.stale()
                    raise sc.Cancelled
                r = llm.review(m.model, (config.PREVIEWS / f"{i}.jpg").read_bytes())
                db.run("INSERT OR REPLACE INTO reviews VALUES(?,?,?)", (i, m.model, json.dumps(r, ensure_ascii=False)))
                done.add(i)
                j.update(done=n)
            lib.stale()
        if profile()["auto"]:   # never undo a set that was arranged by hand
            autopick()

    job.start("review", work)
    return {"ok": True}


def verdict():
    items = lib.get()
    return rating.verdict(profile()["photos"], {i["id"]: i for i in items}, items, rating.Scores(db))


@app.get("/api/rating")
def get_rating():
    return verdict()


@app.post("/api/rate")
def start_rating(m: Model):
    if (m.model, True) not in llm.local_models():
        raise HTTPException(400, "That model is not on this computer or cannot look at pictures.")
    if not profile()["photos"]:
        raise HTTPException(400, "Pick at least one photo first.")

    def work(j):
        scores = rating.Scores(db)

        def each(stage, todo, act):
            j.update(stage=stage, done=0, total=len(todo), started=time.time())
            for n, x in enumerate(todo, 1):
                if j.cancelled:
                    lib.stale()
                    raise sc.Cancelled
                act(x)
                j.update(done=n)

        def check(i):
            r = llm.review(m.model, (config.PREVIEWS / f"{i}.jpg").read_bytes())
            db.run("INSERT OR REPLACE INTO reviews VALUES(?,?,?)", (i, m.model, json.dumps(r, ensure_ascii=False)))

        def score_one(shot):
            scores.add(shot["id"], shot, m.model, llm.rate(m.model, rating.framed_jpeg(shot["id"], shot)))

        def unchecked(ids):
            seen = {r["photo_id"] for r in db.all("SELECT photo_id FROM reviews")}
            return [i for i in dict.fromkeys(ids) if i not in seen]

        shots = [s for s in profile()["photos"] if (config.PREVIEWS / f"{s['id']}.jpg").is_file()]
        todo = unchecked(s["id"] for s in shots)
        if todo:
            each("Checking what is in your photos", todo, check)
            lib.stale()
        each("Rating your photos", [s for s in shots if not scores(s["id"], s)], score_one)

        # Then look for replacements. Checking a candidate can rule it out, so go round until the list settles.
        for _ in range(4):
            items = lib.get()
            by = {i["id"]: i for i in items}
            mine = [s for s in shots if s["id"] in by]
            if not mine:
                return
            chosen, marks = [by[s["id"]] for s in mine], [scores(s["id"], s) for s in mine]
            found = {c["id"]: c for need in rating.needs(chosen, marks, rating.judge(chosen, marks)) for c in rating.candidates(need, chosen, items)}
            todo = unchecked(found)
            if not todo:
                break
            each("Checking photos that could help", todo, check)
            lib.stale()
        each("Rating photos that could help", [s for s in map(rating.plain_shot, found.values()) if not scores(s["id"], s)], score_one)

    job.start("rate", work)
    return {"ok": True}


class Swap(BaseModel):
    id: int
    replaces: int | None = Field(None, ge=1, le=99)   # place in the set, counted from 1
    first: bool = False


@app.post("/api/swap")
def swap(s: Swap):
    item = next((i for i in lib.get() if i["id"] == s.id), None)
    if item is None:
        raise HTTPException(404, "That photo is no longer in the gallery.")
    p = profile()
    shots = p["photos"]
    old = next((x for x in shots if x["id"] == s.id), None)
    new = old or rating.plain_shot(item)
    if old:
        shots.remove(old)
    elif s.replaces is not None:
        if s.replaces > len(shots):
            raise HTTPException(409, "Your set changed. Reload the page.")
        at = s.replaces - 1
        shots.pop(at)
    elif len(shots) >= config.MAX_PHOTOS:
        raise HTTPException(400, f"Tinder takes {config.MAX_PHOTOS} photos at most.")
    shots.insert(0 if s.first else len(shots) if old or s.replaces is None else at, new)
    p["auto"], p["count"] = False, max(2, len(shots))
    db.set("profile", p)
    return {"profile": p}


@app.post("/api/trim")
def trim():
    """Keep the best photos that fit Tinder's limit, in the order they are in."""
    p, by = profile(), {i["id"]: i for i in lib.get()}
    shots = [s for s in p["photos"] if s["id"] in by]
    if len(shots) > config.MAX_PHOTOS:
        items, scores = [by[s["id"]] for s in shots], rating.Scores(db)
        marks = [scores(s["id"], s) for s in shots]
        if all(marks) and len(shots) <= 12:
            keep = rating.best_subset(items, marks, config.MAX_PHOTOS)
        else:   # not rated yet: the gallery ranking and its sense of variety decide
            ids = score.choose(sorted(items, key=lambda i: -i["score"]), config.MAX_PHOTOS)
            ids += [i["id"] for i in sorted(items, key=lambda i: -i["score"]) if i["id"] not in ids]
            keep = [k for k, i in enumerate(items) if i["id"] in ids[:config.MAX_PHOTOS]]
        p["photos"] = [shots[k] for k in keep]
        p["count"], p["auto"] = len(p["photos"]), False
        db.set("profile", p)
    return {"profile": p}


class Shot(BaseModel):
    id: int
    fx: float = Field(ge=0, le=1)
    fy: float = Field(ge=0, le=1)
    zoom: float = Field(1, ge=1, le=3)


class Profile(BaseModel):
    photos: list[Shot] = Field(max_length=99)   # over the limit is allowed here, so an old set can be edited down
    bio: str = Field(max_length=2000)
    count: int = Field(6, ge=2, le=99)
    facts: dict[str, str] = {}
    hobbies: list[str] = []
    tone: str = "warm"
    auto: bool = True


@app.post("/api/profile")
def save(p: Profile):
    db.set("profile", p.model_dump())
    return {"ok": True}


@app.post("/api/bio")
def bio(m: Model):
    if m.model not in [n for n, _ in llm.local_models()]:
        raise HTTPException(400, "That model is not on this computer.")
    p = profile()
    try:
        return {"options": llm.bios(m.model, p["facts"], p["hobbies"], p["tone"])}
    except llm.ModelError as e:
        raise HTTPException(502, str(e))


@app.post("/api/export")
def do_export():
    p = profile()
    if not p["photos"]:
        raise HTTPException(400, "Pick at least one photo first.")
    if (extra := len(p["photos"]) - config.MAX_PHOTOS) > 0:
        raise HTTPException(400, f"Tinder takes {config.MAX_PHOTOS} photos. Take out {extra} first.")
    if len(p["bio"]) > config.MAX_BIO:
        raise HTTPException(400, f"The bio is over {config.MAX_BIO} characters.")
    shots = [{**s, "path": original(s["id"])} for s in p["photos"]]
    if any(s["path"] is None for s in shots):
        raise HTTPException(400, "An original photo is missing. Is the photo drive connected?")
    folder = ex.export([{**s, "path": str(s["path"])} for s in shots], p["bio"])
    db.set("saved", {"folder": str(folder), "photos": p["photos"], "bio": p["bio"]})
    return {"folder": str(folder)}


def original(pid):
    """Where a photo is on this computer: the first of its copies that still exists."""
    row = db.one("SELECT path FROM photos WHERE id=?", (pid,))
    copies = ([row["path"]] if row else []) + [r["path"] for r in db.all("SELECT path FROM files WHERE photo_id=? ORDER BY path", (pid,))]
    return next((Path(x) for x in copies if Path(x).is_file()), None)


def saved_copies():
    """{photo id: cropped copy} from the last save, or {} if that folder is gone."""
    s = db.get("saved")
    if not s:
        return {}
    files = {x["id"]: Path(s["folder"]) / f"{n:02d}.jpg" for n, x in enumerate(s["photos"], 1)}
    return {i: f for i, f in files.items() if f.is_file()}


@app.get("/api/files")
def files():
    p, s, copies = profile(), db.get("saved"), saved_copies()
    out = []
    for x in p["photos"]:
        o = original(x["id"])
        out.append({"id": x["id"], "original": str(o) if o else None, "kind": o.suffix[1:].upper() if o else None,
                    "location": ex.has_location(o) if o else None, "copy": str(copies[x["id"]]) if x["id"] in copies else None})
    ok = bool(s) and len(copies) == len(s["photos"])
    return {"photos": out, "folder": s["folder"] if ok else None,
            "current": ok and s["photos"] == p["photos"] and s["bio"] == p["bio"]}


class Show(BaseModel):
    what: Literal["original", "copy", "all"]
    id: int | None = None


@app.post("/api/show")
def show(s: Show):
    """Open the file manager. Takes a photo number, never a path, so the page can only point at its own photos."""
    copies = saved_copies()
    found = list(copies.values()) if s.what == "all" else [copies.get(s.id) if s.what == "copy" else original(s.id)]
    if not found or found[0] is None:
        raise HTTPException(404, "That file is not there any more. Save the profile again, or check that the photo drive is connected.")
    ex.show_in_folder(found)
    return {"ok": True}


@app.post("/api/forget")
def forget():
    """Delete everything learned from the gallery. Originals and exports are untouched."""
    if job.busy:
        raise HTTPException(409, "Stop the current task first.")
    for t in ("reviews", "faces", "photos", "files", "choices", "stars", "ratings", "kv"):
        db.run(f"DELETE FROM {t}")
    with db.lock:
        db.con.execute("VACUUM")
        db.con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    for d in (config.PREVIEWS, config.THUMBS):
        shutil.rmtree(d, ignore_errors=True)
    db.set("epoch", int(time.time()))
    lib.stale()
    job.info = {"kind": None}
    return {"ok": True}


CACHE = {"Cache-Control": "private, max-age=3600"}


@app.get("/img/{size}/{pid}")
def img(size: str, pid: int):
    folder = {"preview": config.PREVIEWS, "thumb": config.THUMBS}.get(size)
    if folder is None or not (f := folder / f"{pid}.jpg").is_file():
        raise HTTPException(404)
    return FileResponse(f, media_type="image/jpeg", headers=CACHE)


@app.get("/img/face/{fid}/crop")
def face(fid: int):
    r = db.one("SELECT photo_id,x,y,w,h FROM faces WHERE id=?", (fid,))
    if not r or not (f := config.PREVIEWS / f"{r['photo_id']}.jpg").is_file():
        raise HTTPException(404)
    import io
    with Image.open(f) as im:
        w, h = im.size
        cx, cy, s = (r["x"] + r["w"] / 2) * w, (r["y"] + r["h"] / 2) * h, max(r["w"] * w, r["h"] * h) * .85
        c = im.crop((int(cx - s), int(cy - s), int(cx + s), int(cy + s))).resize((200, 200), Image.LANCZOS)
    buf = io.BytesIO()
    c.save(buf, "JPEG", quality=85)
    return Response(buf.getvalue(), media_type="image/jpeg", headers=CACHE)


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")


def scan_only():
    """`bestfoot scan`: the same scan without the page, for the terminal or a timer."""
    roots = db.get("roots", config.DEFAULT_ROOTS)

    class Print:
        cancelled, info, last = False, {}, 0.0

        def update(self, **kw):
            self.info.update(kw)
            if time.time() - self.last > 10 or "stage" in kw:
                self.last = time.time()
                print(*(f"{k}={v}" for k, v in self.info.items() if k != "started"), flush=True)

    try:
        scan_and_group(Print(), roots)
        print("Finished", flush=True)
    except KeyboardInterrupt:
        print("Stopped. Run it again to continue.", flush=True)


def main():
    import uvicorn
    from .models import ensure
    ensure()
    setup()
    if "scan" in sys.argv[1:]:
        return scan_only()
    url = f"http://127.0.0.1:{config.PORT}"
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", config.PORT)) == 0:
            print(f"Bestfoot is already running at {url}")
            return webbrowser.open(url) if "--no-browser" not in sys.argv else None
    if "--no-browser" not in sys.argv:
        threading.Timer(1.0, webbrowser.open, (url,)).start()
    print(f"Bestfoot is at {url}  (Ctrl+C to quit)")
    uvicorn.run(app, host="127.0.0.1", port=config.PORT, log_level="warning")
