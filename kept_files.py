"""What has been read and is kept, to show again at once and with nothing
asked: each answer a small compressed file, the latest used of its kind.

A text shrinks to about a quarter, so four times as many are kept as could be
as they are."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
import zlib
from pathlib import Path

#: Where they are; the phones have a folder of their own (mobile_app).
FOLDER = Path.home() / ".cache" / "getcases_kept"
#: How many of a kind are kept, where it is not MOST: cases' texts, at some
#: 26 KB each, and pages of citing cases, at a few.
MOST = 400
_MOST_OF = {"text": 1600, "citing": 1000}
#: As they are now, and as they were before they were compressed.
_PACKED, _PLAIN = ".z", ".json"


def _path(what: str, key: str, form: str = _PACKED) -> Path:
    name = hashlib.sha1(key.encode("utf-8")).hexdigest()
    return FOLDER / what / f"{name}{form}"


def _write(path: Path, plain: bytes) -> None:
    part = path.with_suffix(f".{threading.get_ident()}.part")
    part.write_bytes(zlib.compress(plain))
    os.replace(part, path)


def _files(folder: Path) -> list:
    return [path for path in folder.iterdir()
            if path.suffix in (_PACKED, _PLAIN)]


def _used(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:             # another thread has just put it away
        return 0.0


def keep(what: str, key: str, answer: dict) -> None:
    """Keep *answer*, of the kind *what*, under *key*; the time goes with it
    as ``kept_at``.  Those of its kind longest without use make room."""
    path = _path(what, key)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _write(path, json.dumps({**answer, "kept_at": time.time()})
               .encode("utf-8"))
        _path(what, key, _PLAIN).unlink(missing_ok=True)
        held = _files(path.parent)
        over = len(held) - _MOST_OF.get(what, MOST)
        if over > 0:
            for old in sorted(held, key=_used)[:over]:
                old.unlink(missing_ok=True)
    except OSError as exc:
        print(f"[kept] {what}: {exc}")


def kept(what: str, key: str) -> "dict | None":
    for form in (_PACKED, _PLAIN):
        path = _path(what, key, form)
        try:
            read = path.read_bytes()
            answer = json.loads(zlib.decompress(read) if form == _PACKED
                                else read)
            os.utime(path)
            return answer
        except (OSError, ValueError, zlib.error):
            continue
    return None


def pack() -> None:
    """Compress what was kept before anything was, as last used."""
    for plain in FOLDER.glob(f"*/*{_PLAIN}"):
        packed = plain.with_suffix(_PACKED)
        try:
            if not packed.exists():
                used = _used(plain)
                _write(packed, plain.read_bytes())
                os.utime(packed, (used, used))
            plain.unlink(missing_ok=True)
        except OSError as exc:
            print(f"[kept] {plain.name}: {exc}")


def clear() -> None:
    shutil.rmtree(FOLDER, ignore_errors=True)
