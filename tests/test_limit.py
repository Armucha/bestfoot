import pytest

from bestfoot import config, export, server
from test_hiding import H, app, view  # noqa: F401


def too_many(**kw):
    """As if the limit had been higher when this set was made."""
    shots = [{"id": i, "fx": .5, "fy": .5, "zoom": 1 + i / 10} for i in (5, 4, 3, 2, 1)]
    server.db.set("profile", {**server.profile(), "photos": shots, "count": 5, "auto": False, **kw})
    return shots


@pytest.fixture(autouse=True)
def three(monkeypatch):
    monkeypatch.setattr(config, "MAX_PHOTOS", 3)


def ids():
    return [p["id"] for p in server.profile()["photos"]]


def test_tinder_limit_is_six():
    import importlib
    assert importlib.reload(config).MAX_PHOTOS == 6


def test_old_set_stays_whole_and_editable(app):
    shots = too_many()
    assert view(app)[2] == [5, 4, 3, 2, 1]
    body = {**server.profile(), "photos": shots[1:], "count": 4}
    assert app.post("/api/profile", json=body, headers=H).status_code == 200 and ids() == [4, 3, 2, 1]


def test_too_many_cannot_be_saved(app, monkeypatch):
    too_many()
    monkeypatch.setattr(export, "export", lambda *a: pytest.fail("exported"))
    r = app.post("/api/export", headers=H)
    assert r.status_code == 400 and r.json()["detail"] == "Tinder takes 3 photos. Take out 2 first."


def test_trim_keeps_order_framing_and_the_hand_made_mark(app):
    too_many()
    p = app.post("/api/trim", headers=H).json()["profile"]
    got = [x["id"] for x in p["photos"]]
    assert len(got) == 3 and got == [i for i in (5, 4, 3, 2, 1) if i in got] and not p["auto"]
    assert all(x["zoom"] == 1 + x["id"] / 10 for x in p["photos"])
    assert app.post("/api/trim", headers=H).json()["profile"]["photos"] == p["photos"]


def test_automatic_choice_and_additions_respect_the_limit(app):
    assert len(app.post("/api/autopick", json={"count": 9, "keep": []}, headers=H).json()["profile"]["photos"]) == 3
    left = next(i for i in (1, 2, 3, 4, 5) if i not in ids())
    assert app.post("/api/swap", json={"id": left}, headers=H).status_code == 400


def test_topping_up_a_hand_made_set_keeps_it_hand_made(app):
    too_many(photos=[{"id": 5, "fx": .5, "fy": .5, "zoom": 1}, {"id": 3, "fx": .5, "fy": .5, "zoom": 1}])
    p = app.post("/api/autopick", json={"count": 3, "keep": [5, 3]}, headers=H).json()["profile"]
    assert [x["id"] for x in p["photos"]][:2] == [5, 3] and len(p["photos"]) == 3 and not p["auto"]
