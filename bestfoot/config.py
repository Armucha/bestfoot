import os
from pathlib import Path

DATA = Path(os.environ.get("BESTFOOT_DATA", Path.home() / ".local/share/bestfoot"))
MODELS = Path(os.environ.get("BESTFOOT_MODELS", Path.home() / ".local/share/bestfoot/models"))
PREVIEWS = DATA / "previews"
THUMBS = DATA / "thumbs"
DB = DATA / "library.db"

DEFAULT_ROOTS = [p for p in (str(Path.home() / "Pictures"),) if os.path.isdir(p)]
EXPORT_PARENT = Path(os.environ.get("BESTFOOT_EXPORT", Path.home() / "Pictures"))

OLLAMA = "http://127.0.0.1:11434"
PORT = int(os.environ.get("BESTFOOT_PORT", 7788))

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".avif", ".cr2", ".nef", ".arw", ".dng"}
RAW_EXT = {".cr2", ".nef", ".arw", ".dng"}
# Folder names that never hold profile photos. Compared in lower case.
SKIP_DIRS = {".thumbnails", "thumbnails", "@eadir", "screenshots", "memes", "digikam database",
             "sticker pack signal", "node_modules", "$recycle.bin", ".trash", "trash"}

MAX_PHOTOS = 6        # Tinder's limit. Sets saved under a higher limit stay as they are until trimmed.
MAX_BIO = 500         # Tinder's limit
CROP = (4, 5)         # portrait crop used by the preview and the export
EXPORT_SIZE = (1200, 1500)
