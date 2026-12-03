from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path
from typing import Any

from .config import settings


def ensure_data_dirs() -> Path:
    data = settings.resolved_data_dir()
    for sub in ["books", "word-audio-cache", "recordings", "certs"]:
        (data / sub).mkdir(parents=True, exist_ok=True)
    return data


def slugify_book_id(raw: str) -> str:
    s = raw.strip().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s or "book"


def book_dir(book_id: str) -> Path:
    safe_id = slugify_book_id(book_id)
    return ensure_data_dirs() / "books" / safe_id


def book_json_path(book_id: str) -> Path:
    return book_dir(book_id) / "book.json"


def read_book_json(book_id: str) -> dict[str, Any]:
    path = book_json_path(book_id)
    if not path.exists():
        raise FileNotFoundError(f"Book not found: {book_id}")
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def atomic_write_book_json(book_id: str, data: dict[str, Any]) -> Path:
    """Atomically write book.json via .tmp -> os.replace, preserving .bak."""
    target = book_json_path(book_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".json.tmp")
    bak = target.with_suffix(".json.bak")

    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())

    if target.exists():
        shutil.copy2(target, bak)
    os.replace(tmp, target)
    return target
