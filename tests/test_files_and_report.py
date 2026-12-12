import json
from pathlib import Path

import pytest
from PIL import Image

from bestfoot import config, export, server
from test_hiding import H, app, view  # noqa: F401

NO = {"caption": "", "just_posing": True, "knees_or_feet_visible": False, "outdoors": False, "hobby": "", "sunglasses": False,
      "mirror_selfie": False, "child_visible": False, "messy_background": False, "is_screenshot_or_document": False}


def reviewed(pid, **kw):
    server.db.run("INSERT OR REPLACE INTO reviews VALUES(?,'m',?)", (pid, json.dumps({**NO, **kw})))
    server.lib.stale()


def test_no_report_before_a_second_look(app):
    assert app.get("/api/photos").json()["second"] is None


def test_report_counts_only_what_the_second_look_added(app):
    reviewed(3, sunglasses=True, mirror_selfie=True)
    reviewed(4)
    reviewed(5, just_posing=False, hobby="cycling")
    d = app.get("/api/photos").json()
    by = {p["id"]: p for p in d["photos"]}
    assert d["second"]["looked"] == 3 and d["second"]["found"] == {"sunglasses": 1, "mirror selfie": 1}
    assert by[3]["second"]["found"] == ["sunglasses", "mirror selfie"] and "second" not in by[1]
    assert by[5]["second"]["was"] == "close" and by[5]["role"] == "doing" and d["second"]["rows"] == 1
    assert by[4]["second"] == {"found": [], "was": None} and d["second"]["changed"] == 2
    assert d["second"]["waiting"] == 1   # photo 1; photo 2 is another shot of it, 6 is left out


def test_a_document_found_by_the_second_look_is_listed_and_can_return(app, monkeypatch):
    from bestfoot import score
    from test_roles import SEEN
    monkeypatch.setattr(score, "describe", lambda e: [{**SEEN, "junk": .4} for _ in e])
    reviewed(4, is_screenshot_or_document=True)
    d = app.get("/api/photos").json()
    assert d["second"]["dropped"] == 1 and (4, "empty") in {(p["id"], p["why"]) for p in d["hidden"]}
    app.post("/api/unhide", json={"ids": [4]}, headers=H)
    assert 4 in view(app)[0]


@pytest.fixture
def real(app, tmp_path, monkeypatch):
    """Give photos 3 and 4 real files, 4 only as a second copy because its first path is gone."""
    monkeypatch.setattr(config, "EXPORT_PARENT", tmp_path / "out")
    ex = Image.Exif()
    ex.get_ifd(0x8825)[2] = (54.0, 41.0, 0.0)
    a, b = tmp_path / "a b's ąž.jpg", tmp_path / "copy.jpg"
    Image.new("RGB", (900, 1200), "teal").save(a, exif=ex)
    Image.new("RGB", (900, 1200), "navy").save(b)
    server.db.run("UPDATE photos SET path=? WHERE id=3", (str(a),))
    server.db.run("INSERT INTO files VALUES(?,1,1,4,NULL)", (str(b),))
    server.db.set("profile", {**server.profile(), "auto": False, "photos": [{"id": i, "fx": .5, "fy": .5, "zoom": 1} for i in (4, 3)]})
    shown = []
    monkeypatch.setattr(export, "show_in_folder", shown.append)
    return app, a, b, shown


def test_files_lists_originals_then_ready_copies(real):
    app, a, b, _ = real
    d = app.get("/api/files").json()
    assert [p["original"] for p in d["photos"]] == [str(b), str(a)] and [p["location"] for p in d["photos"]] == [False, True]
    assert d["folder"] is None and all(p["copy"] is None for p in d["photos"])
    folder = app.post("/api/export", headers=H).json()["folder"]
    d = app.get("/api/files").json()
    assert d["folder"] == folder and d["current"] and [Path(p["copy"]).name for p in d["photos"]] == ["01.jpg", "02.jpg"]
    server.db.set("profile", {**server.profile(), "bio": "new"})
    assert not app.get("/api/files").json()["current"]


def test_show_takes_photo_numbers_only(real):
    app, a, b, shown = real
    assert app.post("/api/show", json={"what": "original", "id": 3}, headers=H).status_code == 200 and shown == [[a]]
    assert app.post("/api/show", json={"what": "copy", "id": 3}, headers=H).status_code == 404
    assert app.post("/api/show", json={"what": "all"}, headers=H).status_code == 404
    assert app.post("/api/show", json={"what": "/etc", "id": 3}, headers=H).status_code == 422
    assert app.post("/api/show", json={"what": "original", "id": 3}).status_code == 403
    app.post("/api/export", headers=H)
    app.post("/api/show", json={"what": "all"}, headers=H)
    assert [p.name for p in shown[-1]] == ["01.jpg", "02.jpg"]


def test_deleted_export_folder_is_noticed(real):
    app, *_ = real
    folder = Path(app.post("/api/export", headers=H).json()["folder"])
    (folder / "01.jpg").unlink()
    assert app.get("/api/files").json()["folder"] is None
