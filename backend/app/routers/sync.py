from __future__ import annotations

import gzip
import io
import json
import os
import shutil
import uuid
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

import httpx
from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel

from ..config import settings
from ..db import get_conn, index_book_from_json
from ..services.dict_service import word_audio_cache_path
from ..storage import book_dir, ensure_data_dirs, read_book_json, slugify_book_id

router = APIRouter(tags=["sync"])


class PushBookReq(BaseModel):
    remoteUrl: str = ""
    syncKey: str = ""


def _collect_book_word_keys(book_data: dict[str, Any]) -> set[str]:
    keys: set[str] = set()
    for page in book_data.get("pages", []):
        for sent in page.get("sentences", []):
            for tok in sent.get("tokens", []):
                w = str(tok.get("word", "")).strip().lower()
                lm = str(tok.get("lemma", "")).strip().lower()
                if w:
                    keys.add(w)
                if lm:
                    keys.add(lm)
    for k in (book_data.get("wordAudioOverrides") or {}).keys():
        ks = str(k).strip().lower()
        if ks:
            keys.add(ks)
    return keys


def build_book_package_bytes(book_id: str) -> bytes:
    """Package a single confirmed/ready book with its assets, glosses, and cached word audio into a zip."""
    bdir = book_dir(book_id)
    if not (bdir / "book.json").is_file():
        raise FileNotFoundError(f"Book not found: {book_id}")

    book_data = read_book_json(book_id)
    sentence_ids = [
        sent["id"]
        for page in book_data.get("pages", [])
        for sent in page.get("sentences", [])
        if sent.get("id")
    ]

    gloss_rows: list[dict[str, str]] = []
    if sentence_ids:
        with get_conn() as conn:
            placeholders = ",".join("?" for _ in sentence_ids)
            rows = conn.execute(
                f"SELECT lemma, sentence_id, pos, zh_basic, zh_context FROM word_gloss WHERE sentence_id IN ({placeholders})",
                sentence_ids,
            ).fetchall()
            gloss_rows = [dict(r) for r in rows]

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for fpath in bdir.rglob("*"):
            if not fpath.is_file():
                continue
            rel = fpath.relative_to(bdir).as_posix()
            if rel.endswith((".tmp", ".bak")):
                continue
            # Do not ship raw huge full-book audio if not needed? Keep pages/ and book.json and source/ metadata cleanly
            zf.write(fpath, arcname=rel)

        zf.writestr("sync_meta/word_gloss.json", json.dumps(gloss_rows, ensure_ascii=False))

        seen_audio: set[str] = set()
        for wk in sorted(_collect_book_word_keys(book_data)):
            ap = word_audio_cache_path(wk)
            if ap.is_file() and ap.name not in seen_audio:
                seen_audio.add(ap.name)
                zf.write(ap, arcname=f"sync_meta/word_audio/{ap.name}")

    return buf.getvalue()


def _safe_extract_zip(raw_zip: bytes, dest_dir: Path) -> None:
    dest_resolved = dest_dir.resolve()
    with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            posix = PurePosixPath(info.filename)
            if posix.is_absolute() or ".." in posix.parts:
                raise HTTPException(status_code=400, detail=f"非法压缩包路径: {info.filename}")
            target = (dest_resolved / Path(*posix.parts)).resolve()
            if dest_resolved not in target.parents:
                raise HTTPException(status_code=400, detail=f"非法压缩包越界路径: {info.filename}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst)


@router.get("/api/sync/manifest")
def sync_manifest():
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, level, title, review_status, page_count, content_page_count, updated_at FROM books_index ORDER BY level ASC, title ASC"
        ).fetchall()
        ec_row = conn.execute("SELECT COUNT(*) AS cnt FROM ecdict").fetchone()
    return {
        "books": [dict(r) for r in rows],
        "ecdictCount": int(ec_row["cnt"]) if ec_row else 0,
    }


@router.post("/api/sync/upload-book")
async def sync_upload_book(file: UploadFile = File(...)):
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="同步包为空")

    data_root = ensure_data_dirs()
    books_root = data_root / "books"
    stage_dir = books_root / f".sync-tmp-{uuid.uuid4().hex[:10]}"
    stage_dir.mkdir(parents=True, exist_ok=True)

    try:
        try:
            _safe_extract_zip(raw, stage_dir)
        except zipfile.BadZipFile:
            raise HTTPException(status_code=400, detail="同步包格式无效（需要 ZIP 格式）")

        book_json = stage_dir / "book.json"
        if not book_json.is_file():
            raise HTTPException(status_code=400, detail="同步包缺少 book.json")

        book_data = json.loads(book_json.read_text(encoding="utf-8"))
        book_id = slugify_book_id(str(book_data.get("id", "")))
        if not book_id:
            raise HTTPException(status_code=400, detail="book.json 缺少有效的 id")
        book_data["id"] = book_id
        book_json.write_text(json.dumps(book_data, ensure_ascii=False, indent=2), encoding="utf-8")

        # Restore cached word audio & contextual glosses without touching attempts/progress
        meta_dir = stage_dir / "sync_meta"
        gloss_count = 0
        audio_count = 0
        if meta_dir.is_dir():
            gloss_file = meta_dir / "word_gloss.json"
            if gloss_file.is_file():
                gloss_rows = json.loads(gloss_file.read_text(encoding="utf-8"))
                if isinstance(gloss_rows, list) and gloss_rows:
                    with get_conn() as conn:
                        conn.executemany(
                            """
                            INSERT OR REPLACE INTO word_gloss (lemma, sentence_id, pos, zh_basic, zh_context)
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            [
                                (
                                    str(r.get("lemma", "")).lower().strip(),
                                    str(r.get("sentence_id", "")),
                                    str(r.get("pos", "")),
                                    str(r.get("zh_basic", "")),
                                    str(r.get("zh_context", "")),
                                )
                                for r in gloss_rows
                                if r.get("lemma") and r.get("sentence_id")
                            ],
                        )
                        gloss_count = len(gloss_rows)

            word_audio_dir = meta_dir / "word_audio"
            if word_audio_dir.is_dir():
                cache_dir = data_root / "word-audio-cache"
                cache_dir.mkdir(parents=True, exist_ok=True)
                for wav in word_audio_dir.glob("*.wav"):
                    if wav.is_file():
                        shutil.copy2(wav, cache_dir / wav.name)
                        audio_count += 1

            shutil.rmtree(meta_dir, ignore_errors=True)

        target_dir = book_dir(book_id)
        backup_dir = books_root / f".sync-bak-{book_id}-{uuid.uuid4().hex[:6]}"
        if target_dir.exists():
            os.replace(target_dir, backup_dir)
        try:
            os.replace(stage_dir, target_dir)
        except Exception:
            if backup_dir.exists() and not target_dir.exists():
                os.replace(backup_dir, target_dir)
            raise
        finally:
            if backup_dir.exists():
                shutil.rmtree(backup_dir, ignore_errors=True)

        index_book_from_json(book_id)
        return {
            "ok": True,
            "bookId": book_id,
            "title": book_data.get("title", book_id),
            "glossSynced": gloss_count,
            "wordAudioSynced": audio_count,
        }
    finally:
        if stage_dir.exists():
            shutil.rmtree(stage_dir, ignore_errors=True)


@router.post("/api/sync/upload-ecdict")
async def sync_upload_ecdict(file: UploadFile = File(...)):
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="词典文件为空")

    if raw[:2] == b"\x1f\x8b":
        text = gzip.decompress(raw).decode("utf-8")
    else:
        text = raw.decode("utf-8")

    batch: list[tuple[str, str, str, str, str]] = []
    inserted = 0
    with get_conn() as conn:
        for line in text.splitlines():
            s = line.strip()
            if not s:
                continue
            item = json.loads(s)
            word = str(item.get("word", "")).strip()
            if not word:
                continue
            batch.append(
                (
                    word,
                    str(item.get("phonetic", "")),
                    str(item.get("pos", "")),
                    str(item.get("translation", "")),
                    str(item.get("exchange", "")),
                )
            )
            if len(batch) >= 10000:
                conn.executemany(
                    "INSERT OR REPLACE INTO ecdict (word, phonetic, pos, translation, exchange) VALUES (?, ?, ?, ?, ?)",
                    batch,
                )
                inserted += len(batch)
                batch.clear()
        if batch:
            conn.executemany(
                "INSERT OR REPLACE INTO ecdict (word, phonetic, pos, translation, exchange) VALUES (?, ?, ?, ?, ?)",
                batch,
            )
            inserted += len(batch)

    return {"ok": True, "imported": inserted}


@router.post("/api/sync/push/{book_id}")
async def push_book_to_remote(book_id: str, body: PushBookReq | None = None):
    if settings.server_mode != "full":
        raise HTTPException(status_code=403, detail="当前为轻量运行模式，仅桌面导入端支持向外推送")

    remote_url = (body.remoteUrl if body and body.remoteUrl else settings.remote_server_url).strip().rstrip("/")
    sync_key = (body.syncKey if body and body.syncKey else settings.sync_api_key).strip()
    if not remote_url:
        raise HTTPException(status_code=400, detail="未配置 REMOTE_SERVER_URL（例如 http://192.168.1.200:8000）")

    try:
        pkg_bytes = build_book_package_bytes(book_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="本地绘本不存在")

    headers: dict[str, str] = {}
    if sync_key:
        headers["X-Sync-Key"] = sync_key

    async with httpx.AsyncClient(timeout=120.0, verify=False) as client:
        if not sync_key:
            login_resp = await client.post(
                f"{remote_url}/api/auth/login",
                json={"pin": settings.family_pin},
            )
            if login_resp.status_code != 200:
                raise HTTPException(status_code=502, detail=f"远端服务器 PIN 鉴权失败 ({login_resp.status_code})")
            token = login_resp.json().get("token", "")
            if token:
                headers["Authorization"] = f"Bearer {token}"

        files = {"file": (f"{book_id}.zip", pkg_bytes, "application/zip")}
        resp = await client.post(f"{remote_url}/api/sync/upload-book", headers=headers, files=files)
        if resp.status_code >= 400:
            raise HTTPException(status_code=502, detail=f"推送失败 ({resp.status_code}): {resp.text[:200]}")
        return resp.json()
