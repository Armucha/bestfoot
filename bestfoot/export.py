"""Write the finished profile: cropped, full quality, with no location or camera data inside."""
import os
import subprocess
from datetime import datetime

from PIL import Image

from . import config
from .imaging import open_image


def show_in_folder(paths):
    """Open the file manager with these files selected."""
    uris = [p.resolve().as_uri() for p in paths]
    try:
        subprocess.run(["busctl", "--user", "call", "org.freedesktop.FileManager1", "/org/freedesktop/FileManager1",
                        "org.freedesktop.FileManager1", "ShowItems", "ass", str(len(uris)), *uris, ""],
                       check=True, capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError):   # no such service: at least open the folder
        subprocess.Popen(["xdg-open", str(paths[0].parent)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def has_location(path):
    try:
        with Image.open(path) as im:
            return bool(im.getexif().get_ifd(0x8825).get(2))
    except Exception:   # unreadable metadata: do not claim it is clean
        return None


def crop_box(w, h, fx, fy, zoom=1.0):
    """Largest 4:5 window (divided by zoom) centred as near to (fx, fy) as the edges allow."""
    cw, ch = config.CROP
    bw, bh = (h * cw / ch, h) if w / h > cw / ch else (w, w * ch / cw)
    bw, bh = bw / zoom, bh / zoom
    x = min(max(fx * w - bw / 2, 0), w - bw)
    y = min(max(fy * h - bh / 2, 0), h - bh)
    return x, y, x + bw, y + bh


def default_focus(face, w, h):
    """Centre on the face sideways and keep the eyes in the upper part of the frame."""
    x, y, fw, fh = face
    cw, ch = config.CROP
    frac = min(1, w * ch / cw / h)
    return round(x + fw / 2, 4), round(min(max(y + fh * .45 + frac * .14, 0), 1), 4)


def export(photos, bio, parent=None):
    """photos: [{path, fx, fy, zoom}] in order. Returns the new folder."""
    parent = parent or config.EXPORT_PARENT
    base = parent / f"Tinder profile {datetime.now():%Y-%m-%d %H.%M}"
    out, n = base, 2
    while out.exists():
        out, n = base.with_name(f"{base.name} ({n})"), n + 1
    tmp = out.with_name(out.name + ".part")
    tmp.mkdir(parents=True)
    for i, p in enumerate(photos, 1):
        with open(p["path"], "rb") as fh:
            im = open_image(fh.read(), os.path.splitext(p["path"])[1].lower())
        im = im.crop(tuple(round(v) for v in crop_box(*im.size, p["fx"], p["fy"], p.get("zoom", 1))))
        im.thumbnail(config.EXPORT_SIZE, Image.LANCZOS)
        clean = Image.new("RGB", im.size)
        clean.paste(im)
        clean.save(tmp / f"{i:02d}.jpg", "JPEG", quality=93, subsampling=0)
    if bio.strip():
        (tmp / "bio.txt").write_text(bio.strip() + "\n", encoding="utf-8")
    tmp.rename(out)
    return out
