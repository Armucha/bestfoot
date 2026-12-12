from bestfoot import server
from test_files_and_report import reviewed
from test_hiding import H, app, view  # noqa: F401


def star(app, pid, on=True):
    return app.post("/api/star", json={"id": pid, "on": on}, headers=H)


def stars(app):
    return {p["id"] for p in app.get("/api/photos").json()["photos"] if p["star"]}


def test_star_and_unstar(app):
    assert stars(app) == set()
    first = star(app, 3).json()["star"]
    assert first and stars(app) == {3} and star(app, 3).json()["star"] == first   # starring twice keeps its place
    star(app, 3, False)
    assert stars(app) == set()
    assert star(app, 999).status_code == 404 and app.post("/api/star", json={"id": 3, "on": True}).status_code == 403


def test_star_follows_the_photo_through_a_rescan(app):
    star(app, 3)
    server.db.run("PRAGMA foreign_keys=OFF")
    server.db.run("UPDATE photos SET id=30 WHERE id=3")
    server.db.run("UPDATE faces SET photo_id=30 WHERE photo_id=3")
    server.lib.stale()
    assert stars(app) == {30}


def test_stars_do_not_change_the_pick_or_order(app):
    before = app.get("/api/photos").json()
    star(app, 5)
    server.lib.stale()
    after = app.get("/api/photos").json()
    assert [p["id"] for p in before["photos"]] == [p["id"] for p in after["photos"]] and before["profile"] == after["profile"]


def test_hiding_a_similar_shot_spares_the_favourite(app):
    view(app)
    star(app, 2)   # 2 is another take of 1
    r = app.post("/api/hide", json={"ids": [1], "takes": True}, headers=H).json()
    assert r["hidden"] == [1] and stars(app) == {2}


def test_crossing_out_a_favourite_hides_it_and_undo_restores_the_star(app):
    view(app)
    star(app, 3)
    app.post("/api/hide", json={"ids": [3], "takes": True}, headers=H)
    assert 3 not in view(app)[0]
    app.post("/api/unhide", json={"ids": [3]}, headers=H)
    assert stars(app) == {3}


def test_favourite_is_not_dropped_automatically(app, monkeypatch):
    from bestfoot import clip, score
    import numpy as np
    from test_roles import SEEN
    monkeypatch.setattr(score, "describe", lambda e: [{**SEEN, "junk": .4} for _ in e])
    star(app, 4)
    reviewed(4, is_screenshot_or_document=True)
    monkeypatch.setattr(clip, "nobody", lambda e: np.ones(len(e)))
    server.lib.stale()
    assert view(app)[0] == {4}


def test_forget_removes_stars(app, tmp_path, monkeypatch):
    from bestfoot import config
    monkeypatch.setattr(config, "PREVIEWS", tmp_path / "p")
    monkeypatch.setattr(config, "THUMBS", tmp_path / "t")
    star(app, 3)
    assert app.post("/api/forget", headers=H).status_code == 200
    assert server.db.one("SELECT count(*) n FROM stars")["n"] == 0
