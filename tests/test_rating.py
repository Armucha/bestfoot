import json

import numpy as np
import pytest

from bestfoot import config, llm, rating, server
from test_hiding import H, app  # noqa: F401

GOOD = dict(face=9, light=9, focus=9, background=8, expression=8, life=7, works="w", distraction="")


def it(i, role="close", day=None, bad=(), others=0, **k):
    e = np.zeros(64, np.float32)
    e[i] = 1
    return {"id": i, "role": role, "bad": list(bad), "others": others, "full": role == "full", "out": role == "place", "lead": role == "close",
            "lead_score": 1 - i / 100, "score": 1 - i / 100, "face": [.4, .2, .2, .2], "w": 3000, "h": 4000, "taken": day or f"2026-01-{i + 1:02d}",
            "_t": (day or f"2026-01-{i + 1:02d}") + "T10:00:00", "_emb": e, "take_of": None, **k}


ROUNDED = [it(0), it(1, "full"), it(2, "doing"), it(3, "place"), it(4, "people", others=2)]


def part(v, k):
    return next(p["score"] for p in v["parts"] if p["key"] == k)


def test_worst_basic_flaw_holds_a_photo_down():
    assert rating.photo_score(GOOD, it(0)) > 8
    assert rating.photo_score({**GOOD, "face": 1}, it(0)) == 2
    assert rating.photo_score({**GOOD, "light": 3}, it(0)) == 5
    assert rating.photo_score(GOOD, it(0, bad=["sunglasses"])) < rating.photo_score(GOOD, it(0))


def test_rounded_set_beats_lopsided_and_bad_ones():
    full = rating.judge(ROUNDED, [GOOD] * 5)
    same = rating.judge([it(i) for i in range(5)], [GOOD] * 5)
    shades = rating.judge([it(i, bad=["sunglasses"]) for i in range(5)], [GOOD] * 5)
    assert full["overall"] > 8 and full["overall"] > same["overall"] > shades["overall"]
    assert part(full, "variety") == 10 and part(shades, "clear") == 1 and part(shades, "first") == 5
    assert 1 <= rating.judge([it(0, others=5)], [dict.fromkeys(GOOD, 1)])["overall"] <= 2


def test_varied_but_middling_photos_stay_middling_and_ties_are_named():
    meh = {**GOOD, "face": 7, "light": 6, "focus": 6, "background": 4, "expression": 5, "life": 5}
    v = rating.judge(ROUNDED, [meh] * 5)
    assert part(v, "variety") == 10 and v["overall"] < 7.2
    assert "Photos 1, 2, 3, 4 and 5 are the weakest" in v["parts"][1]["why"]


def test_group_photo_first_is_called_out():
    v = rating.judge([ROUNDED[4], *ROUNDED[:4]], [GOOD] * 5)
    assert part(v, "first") == 5 and "first" in rating.needs([ROUNDED[4], *ROUNDED[:4]], [GOOD] * 5, v)


def run(shots, pool, marks):
    by = {i["id"]: i for i in pool}
    return rating.verdict([rating.plain_shot(by[i]) for i in shots], by, pool, lambda pid, shot: marks.get(pid))


def test_every_suggestion_delivers_the_score_it_promises():
    pool = ROUNDED + [it(5), it(6, "full"), it(7, "place"), it(8, "doing")]
    marks = {i["id"]: GOOD for i in pool}
    marks[1] = {**GOOD, "face": 3, "focus": 3}
    shots = [4, 0, 1, 5]   # opens with a group, weak full-length, nothing done, nowhere
    d = run(shots, pool, marks)
    assert d["ready"] and d["needs"][0]["options"]
    for x in d["needs"]:
        for o in x["options"]:
            s = list(shots)
            if "drop" in o:
                s.pop(o["drop"] - 1)
            else:
                if "move" in o:
                    s.remove(o["id"])
                elif o["replaces"]:
                    s.pop(o["replaces"] - 1)
                s.insert(0 if o["first"] else (o["replaces"] - 1 if o["replaces"] else len(s)), o["id"])
            assert run(s, pool, marks)["overall"] == o["after"] >= d["overall"] + rating.GAIN


def test_moving_a_better_opener_to_the_front_is_offered():
    d = run([4, 0, 1, 2, 3], ROUNDED, {i["id"]: GOOD for i in ROUNDED})
    first = next(x for x in d["needs"] if x["key"] == "first")
    assert first["options"][0].get("move") == 2


def test_replacing_the_weakest_only_touches_the_weakest():
    pool = ROUNDED + [it(5), it(6, "full")]
    marks = {i["id"]: GOOD for i in pool}
    marks[0], marks[2] = {**GOOD, "background": 3, "life": 3}, {**GOOD, "face": 2}
    weak = next(x for x in run([0, 1, 2, 3, 4], pool, marks)["needs"] if x["key"] == "weak")
    assert {o["replaces"] or o["drop"] for o in weak["options"]} == {3}


def test_good_opener_is_left_alone_unless_there_is_a_better_one():
    marks = {i["id"]: {**GOOD, "background": 5, "life": 5} for i in ROUNDED}
    assert "first" not in [x["key"] for x in run([0, 1, 2, 3, 4], ROUNDED, marks)["needs"]]
    marks[5] = {**GOOD, "face": 10, "background": 10, "life": 10}
    d = run([0, 1, 2, 3, 4], ROUNDED + [it(5)], marks)
    assert next(x for x in d["needs"] if x["key"] == "first")["options"][0]["id"] == 5


def test_gallery_with_nothing_better_gives_advice_instead():
    d = run([0, 5], [it(0), it(5)], {0: GOOD, 5: GOOD})
    full = next(x for x in d["needs"] if x["key"] == "full")
    assert full["options"] == [] and "shoes" in full["advice"]


def test_flagged_and_used_photos_are_never_suggested():
    pool = ROUNDED + [it(5, bad=["mirror selfie"]), it(6, bad=["sunglasses"]), it(7, take_of=0), it(8)]
    assert [c["id"] for c in rating.candidates("clear", ROUNDED, pool)] == [8]


def test_unrated_photo_means_not_ready():
    d = run([0, 1], ROUNDED, {0: GOOD})
    assert d == {"ready": False, "missing": 1, "rated": 1}


def test_tips_fit_the_photo():
    shot = {"zoom": 1}
    low = {**GOOD, "expression": 2}
    assert not rating.tips(it(0, "doing"), low, shot, .3) and "tense" in rating.tips(it(0), low, shot, .3)[0]
    assert "bmw banners" in rating.tips(it(0), {**GOOD, "background": 2, "distraction": "BMW banners"}, shot, .3)[0]
    assert "Zoom in" in rating.tips(it(0, face=[.4, .2, .08, .08]), {**GOOD, "face": 4}, shot, .08)[0]
    assert len(rating.tips(it(0, bad=["sunglasses"]), dict(GOOD, light=2, focus=2, background=1), shot, .3)) == 2


def test_middle_of_three_and_bad_answers(monkeypatch):
    answers = iter([{**GOOD, "face": 9}, llm.BadAnswer("x"), {**GOOD, "face": 1, "works": "odd"}, {**GOOD, "face": 8, "distraction": "None."}])

    def chat(*a, **k):
        x = next(answers)
        if isinstance(x, Exception):
            raise x
        return x
    monkeypatch.setattr(llm, "chat", chat)
    r = llm.rate("m", b"")
    assert r["face"] == 8 and r["works"] == "w" and r["distraction"] == ""
    monkeypatch.setattr(llm, "chat", lambda *a, **k: (_ for _ in ()).throw(llm.BadAnswer("x")))
    with pytest.raises(llm.ModelError):
        llm.rate("m", b"")


def test_rate_then_swap_through_the_app(app, tmp_path, monkeypatch):
    from PIL import Image
    monkeypatch.setattr(config, "PREVIEWS", tmp_path)
    for i in range(1, 7):
        Image.new("RGB", (960, 1280), (i * 30, 90, 90)).save(tmp_path / f"{i}.jpg")
    monkeypatch.setattr(llm, "local_models", lambda: [("m", True)])
    calls = []
    review = {"caption": "", "just_posing": True, "knees_or_feet_visible": False, "outdoors": False, "hobby": "", "sunglasses": False,
              "mirror_selfie": False, "child_visible": False, "messy_background": False, "is_screenshot_or_document": False}
    monkeypatch.setattr(llm, "review", lambda m, j: dict(review))
    monkeypatch.setattr(llm, "rate", lambda m, j: calls.append(1) or dict(GOOD))
    shots = [{"id": i, "fx": .5, "fy": .4, "zoom": 1} for i in (3, 4)]
    server.db.set("profile", {**server.profile(), "photos": shots, "auto": False})
    assert app.get("/api/rating").json() == {"ready": False, "missing": 2, "rated": 0}

    def rate():
        assert app.post("/api/rate", json={"model": "m"}, headers=H).status_code == 200
        server.job.thread.join(20)
        assert server.job.info.get("finished"), server.job.info
    rate()
    d = app.get("/api/rating").json()
    assert d["ready"] and 1 <= d["overall"] <= 10 and len(d["photos"]) == 2
    n = len(calls)
    rate()
    assert len(calls) == n   # nothing new to look at
    o = next(o for x in d["needs"] for o in x["options"])
    app.post("/api/swap", json={"id": o["id"], "replaces": o["replaces"], "first": o["first"]}, headers=H)
    after = app.get("/api/rating").json()
    assert after["ready"] and after["overall"] == o["after"] and not server.profile()["auto"]
    server.db.set("profile", {**server.profile(), "photos": [{**s, "zoom": 1.5} for s in server.profile()["photos"]]})
    assert not app.get("/api/rating").json()["ready"]   # reframed photos need a new look
    spare = next(i for i in range(1, 6) if i not in [p["id"] for p in server.profile()["photos"]])
    assert app.post("/api/swap", json={"id": spare, "replaces": 9}, headers=H).status_code == 409
    assert app.post("/api/rate", json={"model": "other"}, headers=H).status_code == 400


def test_best_subset_is_the_best_of_all_and_keeps_the_order():
    from itertools import combinations
    items = [it(0), it(1), it(2, "full"), it(3), it(4, "doing"), it(5, "place"), it(6), it(7, "people", others=2)]
    marks = [GOOD, {**GOOD, "face": 3}, GOOD, {**GOOD, "light": 2}, GOOD, GOOD, GOOD, GOOD]
    keep = rating.best_subset(items, marks, 6)
    assert keep == [0, 2, 4, 5, 6, 7]
    total = lambda c: rating.judge([items[k] for k in c], [marks[k] for k in c])["overall"]
    assert total(keep) == max(map(total, combinations(range(8), 6)))
