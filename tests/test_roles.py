import json

import numpy as np
import pytest

from bestfoot import clip, score
from bestfoot.db import DB

SEEN = {"junk": 0, "nude": 0, "mirror": 0, "shades": 0, "filter": 0, "child": 0, "scene": "doing", "scene_p": .9, "scene_text": ""}


def role(tmp_path, monkeypatch, fh, seen=(), review=None):
    db = DB(tmp_path / "t.db")
    e = np.eye(128, dtype=np.float32)[0].tobytes()
    db.run("INSERT INTO photos VALUES(1,'h','p',3000,4000,'2026-06-01T10:00:00',NULL,?,5.5,1,1)", (np.ones(768, np.float32).tobytes(),))
    db.run("INSERT INTO faces(photo_id,x,y,w,h,det,emb,native,sharp,lum,smile,blink,away,yaw,cluster) VALUES(1,.4,.2,.1,?,.9,?,400,300,140,.5,.1,.1,0,1)", (fh, e))
    db.set("me", [1])
    if review:
        db.run("INSERT INTO reviews VALUES(1,'m',?)", (json.dumps({"caption": "", "hobby": "", "outdoors": False, "sunglasses": False,
               "mirror_selfie": False, "child_visible": False, "messy_background": False, "is_screenshot_or_document": False,
               "knees_or_feet_visible": False, "just_posing": True, **review}),))
    monkeypatch.setattr(clip, "nobody", lambda e: np.zeros(len(e)))
    monkeypatch.setattr(score, "describe", lambda e: [{**SEEN, **dict(seen)} for _ in e])
    return score.build(db)[0]["role"]


@pytest.mark.parametrize("fh,seen,review,want", [
    (.10, {}, None, "doing"), (.30, {}, None, "close"), (.14, {"mirror": .95}, None, "close"),
    (.07, {"mirror": .95}, None, "full"), (.10, {}, {"just_posing": True, "knees_or_feet_visible": True}, "full"),
    (.30, {}, {"just_posing": False, "hobby": "cycling"}, "doing"), (.10, {"scene": "place"}, None, "place")])
def test_role(tmp_path, monkeypatch, fh, seen, review, want):
    assert role(tmp_path, monkeypatch, fh, seen, review) == want
