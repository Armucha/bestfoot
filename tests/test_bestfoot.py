import io
from datetime import datetime, timedelta

import numpy as np
import pytest
from PIL import Image

from bestfoot import config, export, imaging, people, scan, score
from bestfoot.db import DB


@pytest.mark.parametrize("path,want", [
    ("/x/IMG_20240512_101112.jpg", "2024-05-12"), ("/x/2021-07-03 beach.heic", "2021-07-03"),
    ("/p/By year/2023/12/10/a.heic", "2023-12-10"), ("/p/202608_a/IMG_1.HEIC", "2026-08-15"),
    ("/p/By year/1970/1/1/a.jpg", None), ("/x/IMG_1234.HEIC", None), ("/x/20241399.jpg", None)])
def test_date_from_path(path, want):
    got = imaging.date_from_path(path)
    assert (got or "")[:10] == (want or "")


@pytest.mark.parametrize("w,h", [(4000, 3000), (3000, 4000), (1000, 1000), (800, 1000), (6000, 2000)])
@pytest.mark.parametrize("fx,fy,z", [(.5, .5, 1), (0, 0, 1), (1, 1, 2.5), (.9, .1, 1.4)])
def test_crop_is_4_5_and_inside(w, h, fx, fy, z):
    l, t, r, b = export.crop_box(w, h, fx, fy, z)
    assert l >= 0 and t >= 0 and r <= w + 1e-6 and b <= h + 1e-6
    assert (r - l) / (b - t) == pytest.approx(.8)


@pytest.mark.parametrize("face", [(.1, .05, .1, .12), (.8, .6, .1, .1), (.4, .3, .3, .5)])
@pytest.mark.parametrize("w,h", [(4000, 3000), (3000, 4000)])
def test_default_focus_keeps_the_face(face, w, h):
    l, t, r, b = export.crop_box(w, h, *export.default_focus(face, w, h))
    x, y, fw, fh = face
    assert l <= x * w + 1 and r >= (x + fw) * w - 1 and t <= y * h + 1 and b >= (y + fh) * h - 1


def test_export_removes_location_and_never_overwrites(tmp_path):
    src = tmp_path / "a.jpg"
    ex = Image.Exif()
    ex[0x0110] = "SecretPhone"
    ex.get_ifd(0x8825)[2] = (54.0, 41.0, 0.0)
    Image.effect_noise((2000, 1500), 60).convert("RGB").save(src, exif=ex, comment=b"SecretNote")
    assert b"SecretPhone" in src.read_bytes()
    shot = {"path": str(src), "fx": .5, "fy": .5, "zoom": 1}
    one, two = export.export([shot], "Labas ąčę", tmp_path), export.export([shot], "", tmp_path)
    assert one != two and not (two / "bio.txt").exists()
    assert (one / "bio.txt").read_text(encoding="utf-8") == "Labas ąčę\n"
    raw = (one / "01.jpg").read_bytes()
    im = Image.open(io.BytesIO(raw))
    assert im.size == config.EXPORT_SIZE and not im.getexif() and b"Secret" not in raw


def item(i, role, sc, emb, day, lead=False, **k):
    e = np.zeros(8, np.float32)
    e[emb] = 1
    t = datetime(2026, 1, 1) + timedelta(days=day)
    return {"id": i, "role": role, "score": sc, "lead": lead, "lead_score": sc if lead else 0, "_emb": e,
            "_t": t.isoformat(), "taken": t.isoformat()[:10], "others": 0, **k}


def test_set_is_varied_and_opens_with_a_clear_face():
    items = [item(1, "people", .9, 0, 0), item(2, "close", .8, 1, 10, True), item(3, "close", .79, 2, 20, True),
             item(4, "doing", .6, 3, 30), item(5, "full", .6, 4, 40), item(6, "place", .6, 5, 50), item(7, "people", .85, 6, 60)]
    items.sort(key=lambda x: -x["score"])
    score.group_takes(items)
    got = score.choose(items, 5)
    roles = [next(x for x in items if x["id"] == g)["role"] for g in got]
    assert got[0] == 2 and {"doing", "full", "place"} <= set(roles)
    assert roles.count("people") <= 1 and roles.index("people") >= 3 if "people" in roles else True


def test_same_moment_keeps_only_the_best_take():
    items = [item(1, "close", .9, 0, 0, True), item(2, "close", .7, 0, 0, True), item(3, "close", .6, 1, 0, True)]
    score.group_takes(items)
    assert items[0]["takes"] == [2] and items[1]["take_of"] == 1 and items[2]["take_of"] is None
    assert 2 not in score.choose(items, 3)


def test_kept_photos_stay_in_order():
    items = [item(i, "close", .9 - i / 100, i, i * 9, True) for i in range(1, 7)]
    score.group_takes(items)
    assert score.choose(items, 4, keep=[5, 3])[:2] == [5, 3]


def test_recent_beats_old():
    assert score.recency(.5) > score.recency(4) > score.recency(9) and score.recency(None) < score.recency(2)


def test_whispers_separates_people():
    rng = np.random.default_rng(0)
    base = np.linalg.qr(rng.normal(size=(128, 3)))[0].T
    E = np.concatenate([b + rng.normal(scale=.03, size=(30, 128)) for b in base]).astype(np.float32)
    E /= np.linalg.norm(E, axis=1, keepdims=True)
    lab = scan.whispers(E)
    assert [len(set(lab[i:i + 30])) for i in (0, 30, 60)] == [1, 1, 1] and len(set(lab)) == 3


def test_walk_skips_junk_folders(tmp_path):
    for p in ("a/x.HEIC", "a/Screenshots/y.png", ".thumbnails/z.jpg", "a/clip.mov", "a/small.jpg"):
        f = tmp_path / p
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"0" * (30_000 if "small" not in p else 10))
    assert [f[0] for f in scan.walk([str(tmp_path)])] == [str(tmp_path / "a/x.HEIC")]


def test_unplugged_drive_forgets_nothing(tmp_path):
    db = DB(tmp_path / "t.db")
    (tmp_path / "drive").mkdir()
    (tmp_path / "gone").mkdir()
    (tmp_path / "drive/other.jpg").write_bytes(b"1")
    for i, root in enumerate(("drive", "gone"), 1):
        db.run("INSERT INTO photos(id,hash,path) VALUES(?,?,?)", (i, str(i), str(tmp_path / root / "p.jpg")))
        db.run("INSERT INTO files VALUES(?,1,1,?,NULL)", (str(tmp_path / root / "p.jpg"), i))
    scan.prune(db, set(), [str(tmp_path / "drive"), str(tmp_path / "gone")])
    assert [r["id"] for r in db.all("SELECT id FROM photos")] == [2]


def test_nobody_chosen_means_no_photos(tmp_path):
    assert people.my_faces(DB(tmp_path / "t.db"), []) == {} and score.build(DB(tmp_path / "u.db")) == []


def test_server_refuses_other_sites(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from bestfoot import server
    monkeypatch.setattr(config, "DB", tmp_path / "s.db")
    monkeypatch.setattr(server, "db", None)
    server.setup()
    c = TestClient(server.app, base_url="http://127.0.0.1")
    assert c.get("/api/state").status_code == 200
    assert c.get("/api/state", headers={"sec-fetch-site": "cross-site"}).status_code == 403
    assert c.get("/api/state", headers={"host": "evil.example"}).status_code == 400
    assert c.post("/api/forget").status_code == 403
    assert c.post("/api/scan", json={"roots": ["/no/such/folder"]}, headers={"x-bestfoot": "1"}).status_code == 400
    assert c.post("/api/export", headers={"x-bestfoot": "1"}).status_code == 400
