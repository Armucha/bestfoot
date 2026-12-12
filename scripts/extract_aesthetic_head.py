"""One-off: pull only the aesthetic head out of a 1.2 GB safetensors file.

The LAION "sac+logos+ava1-l14-linearMSE" head is a stack of linear layers with
no activations, so it collapses exactly to one weight vector and one bias.
"""
import json, struct, sys
import httpx, numpy as np

URL = ("https://huggingface.co/shunk031/aesthetics-predictor-v2-sac-logos-ava1-l14-linearMSE"
       "/resolve/684098de3856fa4678bf800efc05635de5b6cde5/model.safetensors")

def rng(c, a, b):
    r = c.get(URL, headers={"Range": f"bytes={a}-{b}"}); r.raise_for_status()
    assert r.status_code == 206 and len(r.content) == b - a + 1
    return r.content

with httpx.Client(follow_redirects=True, timeout=60) as c:
    n = struct.unpack("<Q", rng(c, 0, 7))[0]
    head = json.loads(rng(c, 8, 7 + n))
    layers = {k: v for k, v in head.items() if k.startswith("layers.")}
    t = {}
    for k, v in layers.items():
        a, b = v["data_offsets"]
        assert v["dtype"] == "F32"
        t[k] = np.frombuffer(rng(c, 8 + n + a, 8 + n + b - 1), "<f4").reshape(v["shape"]).astype(np.float64)
        print(k, v["shape"])
W, B = np.eye(768), np.zeros(768)
for i in sorted({int(k.split(".")[1]) for k in t}):
    w, b = t[f"layers.{i}.weight"], t[f"layers.{i}.bias"]
    W, B = w @ W, w @ B + b
np.savez(sys.argv[1], w=W[0].astype("f4"), b=np.float32(B[0]))
print("saved", W.shape, float(B[0]))
