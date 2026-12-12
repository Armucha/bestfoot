"""Walk the gallery, analyse every distinct photo once, then group faces into people."""
import hashlib
import multiprocessing as mp
import os
import time
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool

import numpy as np

from . import config, imaging


class Cancelled(Exception):
    pass


def walk(roots):
    for root in roots:
        for d, subs, names in os.walk(root):
            subs[:] = sorted(s for s in subs if s.lower() not in config.SKIP_DIRS and not s.startswith("."))
            for n in sorted(names):
                if os.path.splitext(n)[1].lower() in config.IMAGE_EXT and not n.startswith("."):
                    p = os.path.join(d, n)
                    try:
                        st = os.stat(p)
                    except OSError:
                        continue
                    if st.st_size > 20_000:
                        yield p, st.st_size, st.st_mtime


def new_pool():
    n = max(1, (os.cpu_count() or 2) - 1)
    return n, ProcessPoolExecutor(n, mp_context=mp.get_context("spawn"), initializer=imaging.init_worker)


def scan(db, roots, job):
    """job: object with .update(**fields) and .cancelled."""
    job.update(stage="Listing photos", done=0, total=0)
    known = {r["path"]: (r["size"], r["mtime"]) for r in db.all("SELECT path,size,mtime FROM files")}
    found = list(walk(roots))
    todo = [f for f in found if known.get(f[0]) != (f[1], f[2])]
    job.update(stage="Looking at photos", done=0, total=len(todo), found=len(found), started=time.time())
    if todo:
        _analyse_all(db, todo, job)
    prune(db, {f[0] for f in found}, roots)
    job.update(stage="Grouping faces", done=0, total=0)
    cluster(db)


def _analyse_all(db, todo, job):
    from .clip import Vision
    for d in (config.PREVIEWS, config.THUMBS):
        d.mkdir(parents=True, exist_ok=True)
    vision = Vision()
    job.update(device=vision.device)
    hashes = {r["hash"]: r["id"] for r in db.all("SELECT id,hash FROM photos")}
    n, pool = new_pool()
    pending, ready, done, counts = {}, [], 0, {"duplicates": 0, "unreadable": 0}

    def mark(path, size, mtime, pid=None, err=None):
        db.run("INSERT INTO files VALUES(?,?,?,?,?) ON CONFLICT(path) DO UPDATE SET size=excluded.size,"
               "mtime=excluded.mtime,photo_id=excluded.photo_id,error=excluded.error", (path, size, mtime, pid, err))

    def flush():
        if not ready:
            return
        embs, aes = vision.embed([r["clip"] for _, _, r in ready])
        for (f, h, r), e, a in zip(ready, embs, aes):
            store(db, f, h, r, e, float(a), hashes[h])
        ready.clear()

    def accept(f, h, r):
        if r.get("skip"):
            mark(*f, None, r["skip"])
            hashes[h] = None
        else:
            ready.append((f, h, r))
            if len(ready) >= 16:
                flush()

    def failed(f, h, e):
        counts["unreadable"] += 1
        hashes[h] = None
        mark(*f, None, f"{type(e).__name__}: {e}"[:200])

    def collect(futures):
        nonlocal done, pool
        crashed = []
        for fut in futures:
            f, h, _ = pending.pop(fut)
            try:
                r = fut.result()
            except BrokenProcessPool:
                crashed.append((f, h))
                continue
            except Exception as e:
                failed(f, h, e)
            else:
                accept(f, h, r)
            done += 1
        if crashed:
            # One file took a worker down and the whole pool with it. Find it by retrying alone.
            crashed += [(f, h) for f, h, _ in pending.values()]
            pending.clear()
            pool.shutdown(wait=False, cancel_futures=True)
            for f, h in crashed:
                solo = ProcessPoolExecutor(1, mp_context=mp.get_context("spawn"), initializer=imaging.init_worker)
                try:
                    with open(f[0], "rb") as fh:
                        r = solo.submit(imaging.analyse, f[0], fh.read()).result(timeout=120)
                except Exception as e:
                    failed(f, h, e)
                else:
                    accept(f, h, r)
                solo.shutdown(wait=False, cancel_futures=True)
                done += 1
            _, pool = new_pool()
        job.update(done=done, **counts)

    next_id = (db.one("SELECT max(id) m FROM photos")["m"] or 0) + 1
    try:
        for f in todo:
            if job.cancelled:
                raise Cancelled
            try:
                with open(f[0], "rb") as fh:   # one reader keeps a hard drive from thrashing
                    data = fh.read()
            except OSError as e:
                mark(*f, None, str(e)[:200])
                done += 1
                continue
            h = hashlib.blake2b(data, digest_size=16).hexdigest()
            if h in hashes:
                mark(*f, hashes[h], None if hashes[h] else "same file as one already skipped")
                counts["duplicates"] += 1
                done += 1
                continue
            hashes[h] = next_id
            next_id += 1
            pending[pool.submit(imaging.analyse, f[0], data)] = (f, h, None)
            while len(pending) >= n * 2:
                ok, _ = wait(list(pending), return_when=FIRST_COMPLETED)
                collect(ok)
        while pending:
            if job.cancelled:
                raise Cancelled
            ok, _ = wait(list(pending), return_when=FIRST_COMPLETED)
            collect(ok)
    finally:
        try:
            flush()
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
            # A copy can be noted before its original is stored. If the original never made it
            # (stopped early, unreadable), forget the copy too so the next scan looks at it.
            db.run("DELETE FROM files WHERE photo_id IS NOT NULL AND photo_id NOT IN (SELECT id FROM photos)")


def store(db, f, h, r, emb, aes, pid):
    path, size, mtime = f
    keep = any(x["h"] >= .03 for x in r["faces"])
    if keep:
        (config.PREVIEWS / f"{pid}.jpg").write_bytes(r["preview"])
        (config.THUMBS / f"{pid}.jpg").write_bytes(r["thumb"])
    with db.lock, db.con:
        db.con.execute("INSERT INTO photos VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                       (pid, h, path, r["width"], r["height"], r["taken"], r["camera"], emb.tobytes(), aes,
                        len(r["faces"]), int(keep)))
        db.con.executemany(
            "INSERT INTO faces(photo_id,x,y,w,h,det,emb,native,sharp,lum,smile,blink,away,yaw) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(pid, *(x[k] for k in ("x", "y", "w", "h", "det", "emb", "native", "sharp", "lum", "smile", "blink", "away", "yaw")))
             for x in r["faces"]])
        db.con.execute("INSERT INTO files VALUES(?,?,?,?,NULL) ON CONFLICT(path) DO UPDATE SET size=excluded.size,"
                       "mtime=excluded.mtime,photo_id=excluded.photo_id,error=NULL", (path, size, mtime, pid))


def prune(db, present, roots):
    """Forget files that were deleted, but only under folders that are actually there (the drive may be unplugged)."""
    live = [r.rstrip("/") + "/" for r in roots if os.path.isdir(r) and os.listdir(r)]
    gone = [(r["path"],) for r in db.all("SELECT path FROM files")
            if r["path"] not in present and any(r["path"].startswith(x) for x in live)]
    db.many("DELETE FROM files WHERE path=?", gone)
    for p in db.all("SELECT id,path FROM photos"):
        left = db.one("SELECT path FROM files WHERE photo_id=? ORDER BY path=? DESC LIMIT 1", (p["id"], p["path"]))
        if left is None:
            db.run("DELETE FROM photos WHERE id=?", (p["id"],))
            for d in (config.PREVIEWS, config.THUMBS):
                (d / f"{p['id']}.jpg").unlink(missing_ok=True)
        elif left["path"] != p["path"]:
            db.run("UPDATE photos SET path=? WHERE id=?", (left["path"], p["id"]))


def whispers(E, threshold=0.5, k=40, rounds=20, seed=1):
    """Chinese whispers: every face repeatedly adopts the strongest label among its look-alikes."""
    n = len(E)
    nbr = []
    for i in range(0, n, 1024):
        S = E[i:i + 1024] @ E.T
        S[np.arange(len(S)), np.arange(i, i + len(S))] = -1
        top = np.argpartition(-S, min(k, n - 1), axis=1)[:, :k] if n > k else np.tile(np.arange(n), (len(S), 1))
        for row, t in zip(S, top):
            t = t[row[t] > threshold]
            nbr.append((t, row[t] - threshold + .05))
    labels, rng = np.arange(n), np.random.default_rng(seed)
    for _ in range(rounds):
        moved = 0
        for i in rng.permutation(n):
            t, w = nbr[i]
            if len(t):
                ls, inv = np.unique(labels[t], return_inverse=True)
                best = ls[np.bincount(inv, w).argmax()]
                moved += best != labels[i]
                labels[i] = best
        if moved < n * .001:
            break
    return labels


def cluster(db):
    rows = db.all("SELECT id,emb FROM faces WHERE native>=60 AND h>=0.035 AND det>=0.8")
    db.run("UPDATE faces SET cluster=NULL")
    if not rows:
        return
    E = np.stack([np.frombuffer(r["emb"], np.float32) for r in rows])
    labels = whispers(E)
    _, inv, cnt = np.unique(labels, return_inverse=True, return_counts=True)
    rank = np.empty(len(cnt), int)
    rank[np.argsort(-cnt, kind="stable")] = np.arange(1, len(cnt) + 1)
    db.many("UPDATE faces SET cluster=? WHERE id=?", [(int(rank[i]), r["id"]) for i, r in zip(inv, rows)])
