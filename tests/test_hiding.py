import numpy as np
import pytest
from fastapi.testclient import TestClient

from bestfoot import clip, config, people, score, server
from test_roles import SEEN

H = {"x-bestfoot": "1"}


@pytest.fixture
def app(tmp_path, monkeypatch):
    """Six photos of one person. 1 and 2 are the same moment. 6 is a box: no landmarks and nobody in the picture."""
    monkeypatch.setattr(config, "DB", tmp_path / "s.db")
    monkeypatch.setattr(server, "db", None)
    server.setup()
    db = server.db
    face = np.eye(128, dtype=np.float32)[0].tobytes()
    for i in range(1, 7):
        v = np.zeros(768, np.float32)
        v[1 if i == 2 else i] = 1
        db.run("INSERT INTO photos VALUES(?,?,?,3000,4000,?,NULL,?,5.5,1,1)", (i, f"hash{i}", f"p{i}", f"2026-0{1 if i == 2 else i}-01T10:00:00", v.tobytes()))
        db.run("INSERT INTO faces(photo_id,x,y,w,h,det,emb,native,sharp,lum,smile,blink,away,yaw,cluster) VALUES(?,.4,.2,.1,.2,.9,?,400,?,140,?,.1,.1,0,1)",
               (i, face, 300 - i, None if i == 6 else .5))
    db.set("me", [1])
    monkeypatch.setattr(clip, "nobody", lambda e: e[:, 6] * .8)
    monkeypatch.setattr(score, "describe", lambda e: [dict(SEEN) for _ in e])
    return TestClient(server.app, base_url="http://127.0.0.1")


def view(app):
    d = app.get("/api/photos").json()
    return {p["id"] for p in d["photos"]}, {(p["id"], p["why"]) for p in d["hidden"]}, [p["id"] for p in d["profile"]["photos"]]


def test_empty_photo_is_left_out_and_can_be_brought_back(app):
    shown, hidden, picked = view(app)
    assert shown == {1, 2, 3, 4, 5} and hidden == {(6, "empty")} and 6 not in picked
    app.post("/api/unhide", json={"ids": [6]}, headers=H)
    assert view(app)[0] == {1, 2, 3, 4, 5, 6} and view(app)[1] == set()


def test_unconfirmed_face_with_somebody_there_stays(app, monkeypatch):
    monkeypatch.setattr(clip, "nobody", lambda e: np.zeros(len(e)))   # a helmet or a side view
    server.lib.stale()
    assert 6 in view(app)[0]


def test_hiding_takes_the_whole_moment_and_refills_an_automatic_set(app):
    _, _, before = view(app)
    r = app.post("/api/hide", json={"ids": [1], "takes": True}, headers=H).json()
    shown, hidden, picked = view(app)
    assert r["hidden"] == [1, 2] and shown == {3, 4, 5} and {(1, "you"), (2, "you")} <= hidden
    assert 1 in before and not {1, 2} & set(picked) and picked


def test_hiding_one_shot_keeps_the_other_take(app):
    view(app)
    app.post("/api/hide", json={"ids": [1]}, headers=H)
    assert view(app)[0] == {2, 3, 4, 5}


def test_hand_made_set_only_loses_the_hidden_photo(app):
    view(app)
    p = server.profile()
    shots = [{"id": i, "fx": .5, "fy": .5, "zoom": 1.5} for i in (5, 3, 4)]
    server.db.set("profile", {**p, "photos": shots, "auto": False})
    app.post("/api/hide", json={"ids": [3], "takes": True}, headers=H)
    assert view(app)[2] == [5, 4] and server.profile()["photos"][0]["zoom"] == 1.5


def test_hidden_survives_a_rescan_that_renumbers_photos(app):
    view(app)
    app.post("/api/hide", json={"ids": [3]}, headers=H)
    server.db.run("PRAGMA foreign_keys=OFF")
    server.db.run("UPDATE photos SET id=30 WHERE id=3")
    server.db.run("UPDATE faces SET photo_id=30 WHERE photo_id=3")
    server.lib.stale()
    assert 30 not in view(app)[0] and (30, "you") in view(app)[1]


def test_hiding_everything_is_survivable(app):
    view(app)
    app.post("/api/hide", json={"ids": [1, 2, 3, 4, 5]}, headers=H)
    assert view(app)[0] == set() and view(app)[2] == []


def test_group_of_boxes_is_not_offered_as_a_person(app):
    server.db.run("UPDATE faces SET cluster=2 WHERE photo_id=6")
    assert [p["id"] for p in people.listing(server.db)] == [1]
