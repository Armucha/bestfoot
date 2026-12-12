"""CLIP image embeddings, the aesthetic score, and plain-language checks on top of them."""
import hashlib

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

from . import config

KIND = {
    "photo": ["a photo of a person", "a photo of a group of people", "a landscape photo", "a photo of an animal",
              "a photo of food", "a photo of a vehicle", "a photo of a room"],
    "junk": ["a screenshot of a phone app", "a screenshot of a chat conversation", "a photo of a paper document",
             "a photo of an identity card or passport", "a meme with text on it", "a social media post with text",
             "a photo of a computer screen", "a poster or flyer"],
}
# name: (what we are looking for, what it would look like otherwise)
FLAGS = {
    "mirror": (["a mirror selfie of a person holding a phone"], ["a photo of a person taken by someone else", "a selfie at arm's length"]),
    "shades": (["a person wearing sunglasses"], ["a person whose eyes are clearly visible", "a person without glasses"]),
    "filter": (["a selfie with a cartoon face filter or animal ears"], ["an unedited natural photo of a person"]),
    "child": (["a photo of a baby", "a photo with a small child"], ["a photo of an adult", "a photo of adults"]),
    "nude": (["a nude person", "a person in underwear"], ["a person wearing clothes", "a person in sportswear", "a person in swimwear at the beach"]),
}
SCENE = {
    "doing": ["a person riding a bicycle", "a person running a race", "a person swimming", "a person hiking with a backpack",
              "a person climbing", "a person skiing or snowboarding", "a person playing a sport", "a person playing a musical instrument",
              "a person cooking", "a person repairing something", "a person working out in a gym", "a person paddling a kayak",
              "a person with a dog", "a person holding a cat", "a person holding a trophy or medal", "a person driving or riding a motorcycle"],
    "place": ["a person in front of a mountain landscape", "a person on a beach by the sea", "a tourist in front of a landmark",
              "a person in a forest", "a person in an old town street", "a person by a lake at sunset", "a person standing in a field"],
    "casual": ["a person sitting on a sofa at home", "a person at a desk", "a person in a restaurant", "a person in a car",
               "a person in a bedroom", "a selfie indoors", "a portrait against a wall", "a person at a party"],
}
# Is anyone there at all? Every "a person ..." line above also counts as somebody.
SOMEBODY = ["a photo of a person", "a photo of a group of people", "a selfie", "a close-up of a face"]
NOBODY = ["a parked car with nobody in it", "cardboard boxes", "a parcel on the floor", "an object on a table",
          "a product photo for an online listing", "an empty room with no people", "an empty street with no people",
          "a landscape with no people", "a plate of food", "a cat or dog with no people", "computer parts and cables",
          "a laptop computer", "a parked bicycle", "clothes or shoes laid out", "a drawing or cartoon", "a sign or label with text"]


def softmax(x):
    e = np.exp(x - x.max(-1, keepdims=True))
    return e / e.sum(-1, keepdims=True)


class Vision:
    def __init__(self):
        if hasattr(ort, "preload_dlls"):
            ort.preload_dlls()
        self.s = ort.InferenceSession(str(config.MODELS / "clip_vision_fp16.onnx"),
                                      providers=["CUDAExecutionProvider", "CPUExecutionProvider"])
        self.device = "GPU" if "CUDAExecutionProvider" in self.s.get_providers() else "CPU"
        head = np.load(config.MODELS / "aesthetic_head.npz")
        self.w, self.b = head["w"], float(head["b"])

    def embed(self, batch):
        e = self.s.run(None, {"pixel_values": np.stack(batch)})[0].astype(np.float32)
        e /= np.linalg.norm(e, axis=1, keepdims=True) + 1e-9
        return e, e @ self.w + self.b


def text_embeddings():
    """{prompt: vector}, cached on disk because the text model never needs to run twice."""
    prompts = [p for g in (KIND, SCENE) for v in g.values() for p in v] + [p for a, b in FLAGS.values() for p in a + b]
    prompts = list(dict.fromkeys(prompts + SOMEBODY + NOBODY))
    tag = hashlib.sha1("\n".join(prompts).encode()).hexdigest()[:12]
    cache = config.DATA / f"prompts-{tag}.npz"
    if cache.exists():
        return dict(zip(prompts, np.load(cache)["e"]))
    tok = Tokenizer.from_file(str(config.MODELS / "clip_tokenizer.json"))
    s = ort.InferenceSession(str(config.MODELS / "clip_text_fp16.onnx"), providers=["CPUExecutionProvider"])
    vecs = []
    for p in prompts:
        ids = np.array([tok.encode(p).ids], np.int64)
        v = s.run(None, {"input_ids": ids})[0][0].astype(np.float32)
        vecs.append(v / np.linalg.norm(v))
    config.DATA.mkdir(parents=True, exist_ok=True)
    np.savez(cache, e=np.stack(vecs))
    return dict(zip(prompts, vecs))


def nobody(embs: np.ndarray) -> np.ndarray:
    """Probability that there is no person in each image."""
    T = text_embeddings()
    some = SOMEBODY + [p for ps in SCENE.values() for p in ps if p.startswith(("a person", "a tourist"))]
    return softmax(100 * embs @ np.stack([T[p] for p in some + NOBODY]).T)[:, len(some):].sum(1)


def describe(embs: np.ndarray) -> list[dict]:
    """For each image: junk probability, flag probabilities, scene type and its best-matching prompt."""
    T = text_embeddings()

    def group(g):
        names = [(n, p) for n, ps in g.items() for p in ps]
        return names, softmax(100 * embs @ np.stack([T[p] for _, p in names]).T)

    kn, kp = group(KIND)
    sn, sp = group(SCENE)
    out = [{"junk": float(sum(r[i] for i, (n, _) in enumerate(kn) if n == "junk"))} for r in kp]
    for name, (a, b) in FLAGS.items():
        p = softmax(100 * embs @ np.stack([T[x] for x in a + b]).T)[:, :len(a)].sum(1)
        for o, v in zip(out, p):
            o[name] = float(v)
    for o, r in zip(out, sp):
        tot = {n: float(sum(r[i] for i, (m, _) in enumerate(sn) if m == n)) for n in SCENE}
        o["scene"] = max(tot, key=tot.get)
        o["scene_p"] = tot[o["scene"]]
        o["scene_text"] = sn[int(r.argmax())][1]
    return out
