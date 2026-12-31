"""Where the app keeps its files, and safe handling of user-supplied names."""

import os
import re
from pathlib import Path

DATA = Path(os.environ.get("GROOVEBOX_DATA") or Path.home() / ".local/share/lapis-groovebox")
CONFIG = Path(os.environ.get("GROOVEBOX_CONFIG") or Path.home() / ".config/lapis-groovebox")
FONTS = DATA / "soundfonts"

# File kinds the web panel can list and download, with the extensions each may hold.
KINDS = {
    "projects": {".json"},
    "recordings": {".wav"},
    "exports": {".wav", ".mp3", ".flac", ".mid", ".zip"},
    "samples": {".wav"},
}


def ensure():
    for kind in KINDS:
        (DATA / kind).mkdir(parents=True, exist_ok=True)
    CONFIG.mkdir(parents=True, exist_ok=True)


def safe_name(text, fallback="untitled"):
    """A name usable as a file stem: no separators, no control characters, no leading dot."""
    text = re.sub(r"[^\w \-().]", "", str(text), flags=re.UNICODE)
    text = re.sub(r"\s+", " ", text).strip(" .")[:60].strip(" .")
    return text or fallback


def resolve(kind, name):
    """The path of an existing file of `kind`, or None if the name is not acceptable."""
    if kind not in KINDS or not isinstance(name, str):
        return None
    if "/" in name or "\\" in name or "\0" in name or name.startswith("."):
        return None
    path = DATA / kind / name
    if path.suffix.lower() not in KINDS[kind] or path.is_symlink() or not path.is_file():
        return None
    return path


def unique(kind, stem, suffix):
    """A path that does not exist yet, adding a number when needed."""
    folder = DATA / kind
    path, n = folder / f"{stem}{suffix}", 2
    while path.exists():
        path, n = folder / f"{stem} {n}{suffix}", n + 1
    return path


def write_atomic(path, text):
    """Replace `path` in one step, so a power cut never leaves half a file."""
    temporary = path.with_name(f".{path.name}.tmp")
    with open(temporary, "w", encoding="utf-8") as out:
        out.write(text)
        out.flush()
        os.fsync(out.fileno())
    os.replace(temporary, path)


def listing(kind):
    files = []
    for path in (DATA / kind).iterdir():
        if path.suffix.lower() in KINDS[kind] and not path.name.startswith(".") and path.is_file():
            info = path.stat()
            files.append({"name": path.name, "size": info.st_size, "time": int(info.st_mtime)})
    return sorted(files, key=lambda f: -f["time"])
