"""Fetch the model files once. After that the app never needs the internet."""
import hashlib
import sys

import httpx

from . import config

HF = "https://huggingface.co"
CLIP = f"{HF}/Xenova/clip-vit-large-patch14/resolve/c307790166907339eed5a9a53a249af534102536"
FILES = {
    "yunet.onnx": (f"{HF}/opencv/face_detection_yunet/resolve/3cc26e7f1014a5ee5d74a42acee58bafc9d0a310/face_detection_yunet_2023mar.onnx",
                   "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"),
    "sface.onnx": (f"{HF}/opencv/face_recognition_sface/resolve/3d7082438a6e4551e840c9b2bb60b71e8da4b524/face_recognition_sface_2021dec.onnx",
                   "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"),
    "face_landmarker.task": ("https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task",
                             "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff"),
    "clip_vision_fp16.onnx": (f"{CLIP}/onnx/vision_model_fp16.onnx", "6e6b9e280b73bdc432b6c3b1c05f33596bbe5570f6825f1174eaa207fc1d22dc"),
    "clip_text_fp16.onnx": (f"{CLIP}/onnx/text_model_fp16.onnx", "643d385d6adbc4b9067f3f94384cc63a8409accb1bfd414496d17df84b161032"),
    "clip_tokenizer.json": (f"{CLIP}/tokenizer.json", "72ed5c96db5729294468543e4bc75fce14ca63f58e37300290189ba1c1e52b85"),
}


def ensure():
    config.MODELS.mkdir(parents=True, exist_ok=True)
    for name, (url, sha) in FILES.items():
        dst = config.MODELS / name
        if dst.exists():
            continue
        print(f"Downloading {name} (first run only)")
        h, part = hashlib.sha256(), dst.with_suffix(dst.suffix + ".part")
        with httpx.stream("GET", url, follow_redirects=True, timeout=60) as r, open(part, "wb") as f:
            r.raise_for_status()
            for chunk in r.iter_bytes(1 << 20):
                f.write(chunk)
                h.update(chunk)
        if h.hexdigest() != sha:
            part.unlink()
            sys.exit(f"{name} did not match its expected checksum. Nothing was installed; try again later.")
        part.rename(dst)
    if not (config.MODELS / "aesthetic_head.npz").exists():
        import shutil
        from pathlib import Path
        shutil.copy(Path(__file__).parent / "aesthetic_head.npz", config.MODELS / "aesthetic_head.npz")
