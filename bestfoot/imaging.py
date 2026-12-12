"""Decode a photo and measure the faces in it. Runs inside worker processes, CPU only."""
import io
import os
import re
from datetime import datetime

import cv2
import numpy as np
import pillow_heif
from PIL import Image, ImageCms, ImageOps

from . import config

pillow_heif.register_heif_opener()
Image.MAX_IMAGE_PIXELS = 220_000_000
SRGB = ImageCms.createProfile("sRGB")
CLIP_MEAN = np.array([0.48145466, 0.4578275, 0.40821073], np.float32)
CLIP_STD = np.array([0.26862954, 0.26130258, 0.27577711], np.float32)

_det = _rec = _lm = None


def init_worker():
    """Load the face models. Their native libraries chatter on stderr while starting, so mute it until they are up."""
    err, null = os.dup(2), os.open(os.devnull, os.O_WRONLY)
    os.dup2(null, 2)
    try:
        _load()
    finally:
        os.dup2(err, 2)
        os.close(err)
        os.close(null)


def _load():
    global _det, _rec, _lm
    try:
        os.nice(10)
    except OSError:
        pass
    cv2.setNumThreads(1)
    import mediapipe as mp
    from mediapipe.tasks import python as tasks
    from mediapipe.tasks.python import vision
    m = config.MODELS
    _det = cv2.FaceDetectorYN.create(str(m / "yunet.onnx"), "", (320, 320), 0.75, 0.3, 200)
    _rec = cv2.FaceRecognizerSF.create(str(m / "sface.onnx"), "")
    opts = vision.FaceLandmarkerOptions(
        base_options=tasks.BaseOptions(model_asset_path=str(m / "face_landmarker.task")),
        output_face_blendshapes=True, output_facial_transformation_matrixes=True, num_faces=1)
    _lm = (mp, vision.FaceLandmarker.create_from_options(opts))


def open_image(data: bytes, ext: str) -> Image.Image:
    """Full-size, upright, sRGB."""
    if ext in config.RAW_EXT:
        import rawpy
        with rawpy.imread(io.BytesIO(data)) as raw:
            try:
                thumb = raw.extract_thumb()
                if thumb.format == rawpy.ThumbFormat.JPEG:
                    im = Image.open(io.BytesIO(thumb.data))
                    if min(im.size) >= 1000:
                        return to_srgb(ImageOps.exif_transpose(im))
            except (rawpy.LibRawNoThumbnailError, rawpy.LibRawUnsupportedThumbnailError):
                pass
            return Image.fromarray(raw.postprocess(use_camera_wb=True))
    im = Image.open(io.BytesIO(data))
    im.load()
    return to_srgb(ImageOps.exif_transpose(im))


def to_srgb(im: Image.Image) -> Image.Image:
    icc = im.info.get("icc_profile")
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        flat = Image.new("RGB", im.size, "white")
        flat.paste(im, mask=im.getchannel("A"))
        im = flat
    if icc and im.mode == "RGB":
        try:
            src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
            if "srgb" not in ImageCms.getProfileDescription(src).lower():
                im = ImageCms.profileToProfile(im, src, SRGB, outputMode="RGB")
        except (ImageCms.PyCMSError, OSError):
            pass
    im = im.convert("RGB")
    im.info.clear()
    return im


def read_exif(data: bytes, ext: str):
    """(taken, camera) from EXIF, or (None, None)."""
    try:
        ex = Image.open(io.BytesIO(data)).getexif()
        sub = ex.get_ifd(0x8769)
        taken = None
        for v in (sub.get(0x9003), sub.get(0x9004), ex.get(0x0132)):
            taken = parse_stamp(str(v)) if v else None
            if taken:
                break
        return taken, (str(ex.get(0x0110)).strip("\x00 ") if ex.get(0x0110) else None)
    except Exception:  # damaged metadata must not lose the photo
        return None, None


def parse_stamp(s):
    m = re.match(r"(\d{4})[:\-](\d\d)[:\-](\d\d)[ T](\d\d):(\d\d):(\d\d)", s)
    if not m:
        return None
    try:
        d = datetime(*map(int, m.groups()))
    except ValueError:
        return None
    return d.isoformat() if 1995 <= d.year <= datetime.now().year + 1 else None


def date_from_path(path: str):
    """Fall back to dates people and phones put in names: IMG_20240512_..., 2024-05-12, .../2024/05/12/."""
    now = datetime.now().year
    name = os.path.basename(path)
    for text, pat in ((name, r"(?<!\d)(20\d\d)[-_.]?([01]\d)[-_.]?([0-3]\d)(?!\d)"),
                      (path, r"/(20\d\d)/([01]?\d)/([0-3]?\d)(?=/)"),
                      (path, r"/(20\d\d)([01]\d)()_?_?[a-z]?/"),
                      (path, r"/(20\d\d)/([01]?\d)()/")):
        for y, m, d in re.findall(pat, text):
            try:
                t = datetime(int(y), int(m), int(d or 15), 12)
            except ValueError:
                continue
            if t.year <= now:
                return t.isoformat()
    return None


def detect(bgr):
    """Two passes: a small one for close selfies, a large one for distant faces."""
    h, w = bgr.shape[:2]
    boxes = []
    for side in (320, 1024):
        s = side / max(h, w)
        small = cv2.resize(bgr, (max(1, round(w * s)), max(1, round(h * s))), interpolation=cv2.INTER_AREA)
        _det.setInputSize((small.shape[1], small.shape[0]))
        _, f = _det.detect(small)
        if f is not None:
            f = f.copy()
            f[:, :14] /= s
            boxes.append(f)
    if not boxes:
        return []
    f = np.concatenate(boxes)
    keep = cv2.dnn.NMSBoxes(f[:, :4].astype(float).tolist(), f[:, 14].astype(float).tolist(), 0.75, 0.35)
    return [f[int(i)] for i in np.array(keep).flatten()]


def yaw_from_points(q):
    """Rough head turn in degrees from eye and nose positions; backup for the landmark model."""
    rx, lx, nx = q[4], q[6], q[8]
    span = abs(lx - rx) or 1
    return float(np.clip((nx - (rx + lx) / 2) / span, -1, 1) * 90)


def expression(full: Image.Image, box):
    x, y, w, h = box
    c = full.crop((int(x - .4 * w), int(y - .4 * h), int(x + 1.4 * w), int(y + 1.4 * h)))
    if max(c.size) > 512:
        c.thumbnail((512, 512))
    mp, lm = _lm
    r = lm.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(np.asarray(c))))
    if not r.face_blendshapes:
        return None
    b = {k.category_name: k.score for k in r.face_blendshapes[0]}
    m = r.facial_transformation_matrixes[0]
    yaw = float(np.degrees(np.arctan2(m[0][2], m[2][2])))
    away = max((b["eyeLookOutLeft"] + b["eyeLookInRight"]) / 2, (b["eyeLookInLeft"] + b["eyeLookOutRight"]) / 2)
    return {"smile": (b["mouthSmileLeft"] + b["mouthSmileRight"]) / 2,
            "blink": max(b["eyeBlinkLeft"], b["eyeBlinkRight"]), "away": away, "yaw": yaw}


def jpeg(im, side, q):
    im = im.copy()
    im.thumbnail((side, side), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=q, optimize=True)
    return buf.getvalue()


def clip_input(im):
    s = 224 / min(im.size)
    r = im.resize((max(224, round(im.width * s)), max(224, round(im.height * s))), Image.BICUBIC)
    l, t = (r.width - 224) // 2, (r.height - 224) // 2
    a = np.asarray(r.crop((l, t, l + 224, t + 224)), np.float32) / 255
    return ((a - CLIP_MEAN) / CLIP_STD).transpose(2, 0, 1).astype(np.float32)


def analyse(path: str, data: bytes) -> dict:
    ext = os.path.splitext(path)[1].lower()
    full = open_image(data, ext)
    if min(full.size) < 480 or max(full.size) / min(full.size) > 3.2:
        return {"skip": "too small or panoramic"}
    taken, camera = read_exif(data, ext)
    view = full.copy()
    view.thumbnail((1280, 1280), Image.LANCZOS)
    bgr = cv2.cvtColor(np.asarray(view), cv2.COLOR_RGB2BGR)
    k = full.width / view.width
    faces = []
    for q in detect(bgr):
        x, y, w, h = (float(v) for v in q[:4])
        if h < 22:
            continue
        emb = _rec.feature(_rec.alignCrop(bgr, q.astype(np.float32))).flatten().astype(np.float32)
        emb /= np.linalg.norm(emb) + 1e-9
        fx, fy, fw, fh = x * k, y * k, w * k, h * k
        g = full.crop((int(fx), int(fy), int(fx + fw), int(fy + fh))).convert("L")
        # Always judged at the same size, otherwise tiny faces look sharper than they are.
        g = np.asarray(g.resize((max(1, round(g.width * 200 / g.height)), 200), Image.LANCZOS))
        e = expression(full, (fx, fy, fw, fh)) if h >= 36 else None
        e = e or {"smile": None, "blink": None, "away": None, "yaw": yaw_from_points(q)}
        faces.append({"x": x / view.width, "y": y / view.height, "w": w / view.width, "h": h / view.height,
                      "det": float(q[14]), "emb": emb.tobytes(), "native": int(fh), "lum": float(g.mean()),
                      "sharp": float(cv2.Laplacian(g, cv2.CV_64F).var()), **e})
    out = {"width": full.width, "height": full.height, "taken": taken or date_from_path(path),
           "camera": camera, "faces": faces, "clip": clip_input(view)}
    if faces:
        out["preview"], out["thumb"] = jpeg(view, 1280, 86), jpeg(view, 420, 80)
    return out
