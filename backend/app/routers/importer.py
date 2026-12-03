from __future__ import annotations

import asyncio
import re
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel

from ..config import settings
from ..db import get_conn, index_book_from_json
from ..services.aligner.silence_dp import align_pages_silence_dp
from ..services.aligner.whisper_aligner import (
    align_pages_and_sentences_with_whisper,
    distribute_sentences_proportionally,
)
from ..services.clip_exporter import export_all_page_clips_aac
from ..services.dict_service import pregenerate_book_assets
from ..services.pdf.pymupdf_parser import PyMuPDFParser
from ..services.text_normalizer import normalize_page_text
from ..storage import atomic_write_book_json, book_dir, read_book_json, slugify_book_id

router = APIRouter(tags=["importer"])
_pdf_parser = PyMuPDFParser()


class LocalImportReq(BaseModel):
    pdfPath: str
    audioPath: str
    title: str = ""
    level: str = "AA"
    useCloudOcr: bool = False
    hasIntroAudio: bool = True


class DraftPageUpdate(BaseModel):
    pageNumber: int
    pageType: str
    text: str
    audioStartSec: float
    audioEndSec: float


class DraftUpdateReq(BaseModel):
    title: str
    level: str
    coverPageNumber: int = 1
    pages: list[DraftPageUpdate]
    wordOverrides: dict[str, dict[str, Any]] = {}
    wordAudioOverrides: dict[str, str] = {}
    realignSilenceDp: bool = False
    hasIntroAudio: bool = True


class BatchItemSpec(BaseModel):
    pdfPath: str
    audioPath: str
    title: str = ""
    level: str = "AA"


class BatchImportReq(BaseModel):
    items: list[BatchItemSpec]
    useCloudOcr: bool = False
    hasIntroAudio: bool = True
    autoConfirmClean: bool = False


_batch_jobs: dict[str, dict[str, Any]] = {}
_latest_batch_id: str | None = None
_batch_tasks: dict[str, asyncio.Task] = {}


def _infer_level_from_path(p: Path) -> str:
    for part in p.parts:
        m = re.fullmatch(r"([A-Za-z]{1,2})(?:-PDF|-MP3)?", part.strip(), re.IGNORECASE)
        if m and m.group(1).upper() in {
            "AA", "A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L",
            "M", "N", "O", "P", "Q", "R", "S", "T", "U", "V", "W", "X", "Y", "Z"
        }:
            return m.group(1).upper()
    return "AA"


@router.get("/api/import/scan")
def scan_import_roots():
    """Scan IMPORT_ROOT whitelist for PDF files, pair matching MP3/M4A/WAV by stem, and annotate existing book status."""
    pairs: list[dict[str, Any]] = []
    audio_exts = {".mp3", ".m4a", ".wav"}

    with get_conn() as conn:
        existing_rows = conn.execute("SELECT id, review_status FROM books_index").fetchall()
    existing_status = {r["id"]: r["review_status"] for r in existing_rows}

    for root in settings.import_roots():
        if not root.exists():
            continue
        audio_by_stem: dict[str, Path] = {}
        pdfs: list[Path] = []
        for f in root.rglob("*"):
            if not f.is_file():
                continue
            ext = f.suffix.lower()
            if ext in audio_exts:
                audio_by_stem[f.stem.lower()] = f
            elif ext == ".pdf":
                pdfs.append(f)

        for pdf in sorted(pdfs, key=lambda x: x.stem.lower()):
            matched_audio = audio_by_stem.get(pdf.stem.lower())
            level = _infer_level_from_path(pdf)
            title = pdf.stem
            bid = slugify_book_id(f"{level}-{title}")
            pairs.append(
                {
                    "bookId": bid,
                    "title": title,
                    "level": level,
                    "pdfPath": str(pdf),
                    "audioPath": str(matched_audio) if matched_audio else "",
                    "reviewStatus": existing_status.get(bid, "none"),
                }
            )
    return {"roots": [str(r) for r in settings.import_roots()], "items": pairs}


async def _run_alignment_for_pages(
    audio_file: Path,
    cover_page: dict[str, Any] | None,
    content_pages: list[dict[str, Any]],
    has_intro_audio: bool,
) -> tuple[str, list[int]]:
    """Shared helper to align cover intro, content pages, and individual sentences."""
    if not content_pages or not audio_file.exists():
        return "none", []

    page_sent_texts = [[s["text"] for s in p.get("sentences", [])] or [p["textSource"]["extracted"]] for p in content_pages]
    wcs = [max(1, len(p["textSource"]["extracted"].split())) for p in content_pages]

    align_method = "whisper-forced"
    low_conf: list[int] = []
    try:
        res = await asyncio.to_thread(
            align_pages_and_sentences_with_whisper,
            audio_file,
            page_sent_texts,
            has_intro_audio,
        )
        cov = res.get("cover")
        if cover_page is not None and cov:
            cover_page["audioStartSec"] = cov["startSec"]
            cover_page["audioEndSec"] = cov["endSec"]
            cover_page["alignConfidence"] = cov["confidence"]
        for p, al in zip(content_pages, res["pages"]):
            p["audioStartSec"] = al["startSec"]
            p["audioEndSec"] = al["endSec"]
            p["alignConfidence"] = al["confidence"]
            if al["confidence"] < 0.72:
                low_conf.append(p["pageNumber"])
            sents = p.get("sentences", [])
            sb_list = al.get("sentences", [])
            if len(sents) == len(sb_list):
                for s_obj, sb in zip(sents, sb_list):
                    s_obj["audioStartSec"] = sb["startSec"]
                    s_obj["audioEndSec"] = sb["endSec"]
            else:
                for s_obj, sb in zip(sents, distribute_sentences_proportionally([s["text"] for s in sents], p["audioStartSec"], p["audioEndSec"])):
                    s_obj["audioStartSec"] = sb["startSec"]
                    s_obj["audioEndSec"] = sb["endSec"]
    except Exception:
        align_method = "silence-dp"
        aligned = await asyncio.to_thread(align_pages_silence_dp, audio_file, wcs, has_intro_audio)
        if cover_page is not None and has_intro_audio and aligned:
            cover_page["audioStartSec"] = 0.0
            cover_page["audioEndSec"] = max(0.5, round(aligned[0]["startSec"] - 0.05, 2))
            cover_page["alignConfidence"] = 0.75
        for p, al in zip(content_pages, aligned):
            p["audioStartSec"] = al["startSec"]
            p["audioEndSec"] = al["endSec"]
            p["alignConfidence"] = al["confidence"]
            if al["confidence"] < 0.72:
                low_conf.append(p["pageNumber"])
            sents = p.get("sentences", [])
            for s_obj, sb in zip(sents, distribute_sentences_proportionally([s["text"] for s in sents], p["audioStartSec"], p["audioEndSec"])):
                s_obj["audioStartSec"] = sb["startSec"]
                s_obj["audioEndSec"] = sb["endSec"]

    return align_method, low_conf


async def _build_draft_book(
    pdf_src: Path,
    audio_src: Path,
    title: str,
    level: str,
    use_cloud_ocr: bool,
    has_intro_audio: bool,
    copy_mode: bool = True,
) -> dict[str, Any]:
    clean_title = title.strip() or pdf_src.stem
    clean_level = level.strip().upper() or _infer_level_from_path(pdf_src)
    book_id = slugify_book_id(f"{clean_level}-{clean_title}")
    bdir = book_dir(book_id)
    source_dir = bdir / "source"
    pages_dir = bdir / "pages"
    source_dir.mkdir(parents=True, exist_ok=True)
    pages_dir.mkdir(parents=True, exist_ok=True)

    dst_pdf = source_dir / "source.pdf"
    dst_audio = source_dir / f"full{audio_src.suffix.lower() or '.mp3'}"
    if copy_mode:
        shutil.copy2(pdf_src, dst_pdf)
        shutil.copy2(audio_src, dst_audio)
    else:
        shutil.move(str(pdf_src), str(dst_pdf))
        shutil.move(str(audio_src), str(dst_audio))

    parsed_pages = await asyncio.to_thread(
        _pdf_parser.parse_pdf, dst_pdf, pages_dir, clean_title, use_cloud_ocr
    )

    pages_json: list[dict[str, Any]] = []
    all_unknown: set[str] = set()
    all_polyphones: list[dict] = []

    for p in parsed_pages:
        if p.page_type == "content":
            norm = normalize_page_text(book_id, p.page_number, p.extracted_text)
            all_unknown.update(norm["unknownWords"])
            for pf in norm["polyphones"]:
                if not any(x["word"] == pf["word"] for x in all_polyphones):
                    all_polyphones.append(pf)
            sents = norm["sentences"]
            warnings = norm["longSentenceWarnings"]
        else:
            sents = []
            warnings = []

        pages_json.append(
            {
                "pageNumber": p.page_number,
                "pageType": p.page_type,
                "image": {"full": p.image_full_rel, "thumb": p.image_thumb_rel},
                "audioStartSec": 0.0,
                "audioEndSec": 0.0,
                "clip": "",
                "alignConfidence": 1.0,
                "textSource": {
                    "extracted": p.extracted_text,
                    "extractMethod": p.extract_method,
                },
                "sentences": sents,
                "warnings": warnings,
            }
        )

    cover_page = next((pg for pg in pages_json if pg["pageType"] == "cover"), None)
    content_pages = [pg for pg in pages_json if pg["pageType"] == "content"]
    align_method, low_conf_pages = await _run_alignment_for_pages(dst_audio, cover_page, content_pages, has_intro_audio)

    book_data: dict[str, Any] = {
        "schemaVersion": 4,
        "id": book_id,
        "title": clean_title,
        "level": clean_level,
        "sourcePdf": "source/source.pdf",
        "audioFile": f"source/{dst_audio.name}",
        "coverPageNumber": 1,
        "review": {"status": "pending", "confirmedAt": ""},
        "alignment": {"method": align_method, "lowConfidencePages": low_conf_pages},
        "wordOverrides": {},
        "wordAudioOverrides": {},
        "unknownWords": sorted(all_unknown),
        "polyphones": all_polyphones,
        "pages": pages_json,
    }
    atomic_write_book_json(book_id, book_data)
    index_book_from_json(book_id)
    return book_data


@router.post("/api/import/from-local")
async def import_from_local(req: LocalImportReq):
    if not settings.is_path_allowed(req.pdfPath) or not settings.is_path_allowed(req.audioPath):
        raise HTTPException(status_code=403, detail="路径不在 IMPORT_ROOT 白名单内")
    pdf_src = Path(req.pdfPath).resolve()
    audio_src = Path(req.audioPath).resolve()
    if not pdf_src.is_file() or not audio_src.is_file():
        raise HTTPException(status_code=404, detail="指定的 PDF 或音频文件不存在")

    book = await _build_draft_book(
        pdf_src, audio_src, req.title, req.level, req.useCloudOcr, req.hasIntroAudio, copy_mode=True
    )
    return {"book": book}


@router.post("/api/import/upload")
async def import_from_upload(
    pdf: UploadFile = File(...),
    audio: UploadFile = File(...),
    title: str = Form(""),
    level: str = Form("AA"),
    useCloudOcr: bool = Form(False),
    hasIntroAudio: bool = Form(True),
):
    tmp_dir = book_dir("_upload_tmp")
    tmp_dir.mkdir(parents=True, exist_ok=True)
    pdf_tmp = tmp_dir / (pdf.filename or "upload.pdf")
    audio_tmp = tmp_dir / (audio.filename or "upload.mp3")
    with pdf_tmp.open("wb") as f:
        shutil.copyfileobj(pdf.file, f)
    with audio_tmp.open("wb") as f:
        shutil.copyfileobj(audio.file, f)

    book = await _build_draft_book(
        pdf_tmp, audio_tmp, title or pdf_tmp.stem, level, useCloudOcr, hasIntroAudio, copy_mode=False
    )
    return {"book": book}


@router.put("/api/import/{book_id}/draft")
async def update_draft(book_id: str, body: DraftUpdateReq):
    try:
        book = read_book_json(book_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="绘本不存在")

    bdir = book_dir(book_id)
    audio_file = bdir / book["audioFile"]

    by_num = {p.pageNumber: p for p in body.pages}
    all_unknown: set[str] = set()
    all_polyphones: list[dict] = []
    old_hashes: dict[str, str] = {}
    for p in book.get("pages", []):
        for s in p.get("sentences", []):
            old_hashes[s["id"]] = s.get("contentHash", "")

    content_pages_refs: list[dict] = []
    cover_page_ref: dict | None = None
    for p in book["pages"]:
        upd = by_num.get(p["pageNumber"])
        if not upd:
            continue
        old_start, old_end = p.get("audioStartSec", 0.0), p.get("audioEndSec", 0.0)
        old_sents = p.get("sentences", [])
        p["pageType"] = upd.pageType
        p["audioStartSec"] = round(upd.audioStartSec, 2)
        p["audioEndSec"] = round(upd.audioEndSec, 2)
        p["textSource"]["extracted"] = upd.text
        if upd.pageType == "cover" and cover_page_ref is None:
            cover_page_ref = p
        if upd.pageType == "content":
            norm = normalize_page_text(book_id, p["pageNumber"], upd.text, body.wordOverrides)
            new_sents = norm["sentences"]
            bounds_changed = (old_start != p["audioStartSec"] or old_end != p["audioEndSec"] or len(old_sents) != len(new_sents))
            if not bounds_changed:
                for ns, os_obj in zip(new_sents, old_sents):
                    if "audioStartSec" in os_obj and "audioEndSec" in os_obj:
                        ns["audioStartSec"] = os_obj["audioStartSec"]
                        ns["audioEndSec"] = os_obj["audioEndSec"]
            else:
                for ns, sb in zip(new_sents, distribute_sentences_proportionally([s["text"] for s in new_sents], p["audioStartSec"], p["audioEndSec"])):
                    ns["audioStartSec"] = sb["startSec"]
                    ns["audioEndSec"] = sb["endSec"]
            p["sentences"] = new_sents
            p["warnings"] = norm["longSentenceWarnings"]
            all_unknown.update(norm["unknownWords"])
            for pf in norm["polyphones"]:
                if not any(x["word"] == pf["word"] for x in all_polyphones):
                    all_polyphones.append(pf)
            content_pages_refs.append(p)
        else:
            p["sentences"] = []
            p["warnings"] = []

    if body.realignSilenceDp and content_pages_refs and audio_file.exists():
        align_method, low_conf = await _run_alignment_for_pages(audio_file, cover_page_ref, content_pages_refs, body.hasIntroAudio)
        book["alignment"]["method"] = align_method
        book["alignment"]["lowConfidencePages"] = low_conf

    # Mark stale attempts if any sentence contentHash changed
    changed_sids: list[tuple[str, str]] = []
    for p in book["pages"]:
        for s in p.get("sentences", []):
            if s["id"] in old_hashes and old_hashes[s["id"]] != s["contentHash"]:
                changed_sids.append((s["id"], s["contentHash"]))
    if changed_sids:
        with get_conn() as conn:
            for sid, new_hash in changed_sids:
                conn.execute(
                    "UPDATE attempts SET stale = 1 WHERE sentence_id = ? AND content_hash != ?",
                    (sid, new_hash),
                )

    book["title"] = body.title.strip() or book["title"]
    book["level"] = body.level.strip().upper() or book["level"]
    book["coverPageNumber"] = body.coverPageNumber
    book["wordOverrides"] = body.wordOverrides
    book["wordAudioOverrides"] = body.wordAudioOverrides
    book["unknownWords"] = sorted(all_unknown)
    book["polyphones"] = all_polyphones
    book["review"]["status"] = "pending"

    atomic_write_book_json(book_id, book)
    index_book_from_json(book_id)
    return {"book": book}


@router.post("/api/import/{book_id}/confirm")
async def confirm_book_review(book_id: str):
    """Parent review gate: export per-page AAC clips, batch pre-generate TTS & glosses, mark confirmed."""
    try:
        book = read_book_json(book_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="绘本不存在")

    bdir = book_dir(book_id)
    full_audio = bdir / book["audioFile"]
    if not full_audio.exists():
        raise HTTPException(status_code=400, detail="原始音频文件丢失")

    content_pages = [p for p in book.get("pages", []) if p.get("pageType") == "content"]
    if not content_pages:
        raise HTTPException(status_code=400, detail="至少需要保留 1 页正文内容")

    for p in content_pages:
        if not p.get("sentences"):
            raise HTTPException(status_code=400, detail=f"第 {p['pageNumber']} 页正文为空，请补充文本或设为忽略页")
        if p["audioEndSec"] <= p["audioStartSec"]:
            raise HTTPException(status_code=400, detail=f"第 {p['pageNumber']} 页音频结束时间必须大于开始时间")

    # Export cover + per-page + per-sentence AAC (.m4a) clips in a single sequential pass (zero MP3 seek drift)
    cover_pages = [p for p in book.get("pages", []) if p.get("pageType") == "cover" and p.get("audioEndSec", 0) > p.get("audioStartSec", 0)]

    def _export_all() -> None:
        specs: list[tuple[Path, float, float]] = []
        for cp in cover_pages:
            clip_rel = f"pages/{cp['pageNumber']:03d}.m4a"
            specs.append((bdir / clip_rel, cp["audioStartSec"], cp["audioEndSec"]))
            cp["clip"] = clip_rel
        for p in content_pages:
            clip_rel = f"pages/{p['pageNumber']:03d}.m4a"
            specs.append((bdir / clip_rel, p["audioStartSec"], p["audioEndSec"]))
            p["clip"] = clip_rel
            sents = p.get("sentences", [])
            if len(sents) == 1:
                sents[0]["audioStartSec"] = p["audioStartSec"]
                sents[0]["audioEndSec"] = p["audioEndSec"]
                sents[0]["clip"] = clip_rel
            elif len(sents) > 1:
                for si, s_obj in enumerate(sents, start=1):
                    st = float(s_obj.get("audioStartSec", p["audioStartSec"]))
                    ed = float(s_obj.get("audioEndSec", p["audioEndSec"]))
                    if ed <= st:
                        st, ed = p["audioStartSec"], p["audioEndSec"]
                    s_clip_rel = f"pages/{p['pageNumber']:03d}_s{si}.m4a"
                    specs.append((bdir / s_clip_rel, st, ed))
                    s_obj["clip"] = s_clip_rel
        export_all_page_clips_aac(full_audio, specs, pad_sec=0.08)

    await asyncio.to_thread(_export_all)

    # Batch pre-generate official TTS word cache & per-page contextual glosses
    pregen_stats = await pregenerate_book_assets(book)

    book["review"] = {
        "status": "confirmed",
        "confirmedAt": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
    }
    atomic_write_book_json(book_id, book)
    index_book_from_json(book_id)
    return {"book": book, "pregen": pregen_stats}


async def _run_batch_job(job_id: str, items: list[BatchItemSpec], use_cloud_ocr: bool, has_intro_audio: bool, auto_confirm_clean: bool) -> None:
    job = _batch_jobs[job_id]
    try:
        for idx, item in enumerate(items):
            if job["cancelRequested"]:
                for rem in job["items"][idx:]:
                    rem["status"] = "cancelled"
                job["status"] = "cancelled"
                job["currentStep"] = "已取消"
                return

            entry = job["items"][idx]
            entry["status"] = "running"
            job["currentIndex"] = idx + 1
            job["currentTitle"] = entry["title"]

            try:
                if not settings.is_path_allowed(item.pdfPath) or not settings.is_path_allowed(item.audioPath):
                    raise ValueError("路径不在白名单内")
                pdf_src = Path(item.pdfPath).resolve()
                audio_src = Path(item.audioPath).resolve()
                if not pdf_src.is_file() or not audio_src.is_file():
                    raise ValueError("PDF 或 MP3 文件不存在")

                job["currentStep"] = f"正在拆页识字与词级对齐 ({entry['title']})"
                book = await _build_draft_book(
                    pdf_src,
                    audio_src,
                    item.title,
                    item.level,
                    use_cloud_ocr,
                    has_intro_audio,
                    copy_mode=True,
                )
                entry["bookId"] = book["id"]
                low_pages = (book.get("alignment") or {}).get("lowConfidencePages") or []
                entry["lowConfidencePages"] = low_pages

                if auto_confirm_clean and not low_pages:
                    job["currentStep"] = f"高置信度自动导出音频切片 ({entry['title']})"
                    confirmed_res = await confirm_book_review(book["id"])
                    entry["reviewStatus"] = confirmed_res["book"]["review"]["status"]
                else:
                    entry["reviewStatus"] = book["review"]["status"]

                entry["status"] = "done"
                job["successCount"] += 1
            except Exception as exc:
                entry["status"] = "error"
                entry["error"] = str(exc)
                job["failedCount"] += 1
            finally:
                job["completedCount"] += 1

        job["status"] = "completed"
        job["currentStep"] = "全部处理完成"
        job["finishedAt"] = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    except Exception as exc:
        job["status"] = "failed"
        job["currentStep"] = f"队列异常: {exc}"


@router.post("/api/import/batch")
async def start_batch_import(req: BatchImportReq):
    global _latest_batch_id
    if _latest_batch_id and _batch_jobs.get(_latest_batch_id, {}).get("status") == "running":
        raise HTTPException(status_code=409, detail="已有批量导入任务正在执行中，请等待完成或先取消")
    if not req.items:
        raise HTTPException(status_code=400, detail="请至少选择 1 本待导入绘本")

    job_id = uuid.uuid4().hex[:12]
    job_items = []
    for it in req.items:
        clean_title = it.title.strip() or Path(it.pdfPath).stem
        clean_level = it.level.strip().upper() or _infer_level_from_path(Path(it.pdfPath))
        job_items.append(
            {
                "bookId": slugify_book_id(f"{clean_level}-{clean_title}"),
                "title": clean_title,
                "level": clean_level,
                "status": "pending",
                "reviewStatus": "none",
                "lowConfidencePages": [],
                "error": "",
            }
        )

    job_state: dict[str, Any] = {
        "jobId": job_id,
        "status": "running",
        "cancelRequested": False,
        "total": len(req.items),
        "completedCount": 0,
        "successCount": 0,
        "failedCount": 0,
        "currentIndex": 0,
        "currentTitle": "",
        "currentStep": "准备队列...",
        "startedAt": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "finishedAt": "",
        "items": job_items,
    }
    _batch_jobs[job_id] = job_state
    _latest_batch_id = job_id
    _batch_tasks[job_id] = asyncio.create_task(
        _run_batch_job(job_id, req.items, req.useCloudOcr, req.hasIntroAudio, req.autoConfirmClean)
    )
    return {"job": job_state}


@router.get("/api/import/batch/latest")
def get_latest_batch_job():
    if not _latest_batch_id or _latest_batch_id not in _batch_jobs:
        return {"job": None}
    return {"job": _batch_jobs[_latest_batch_id]}


@router.get("/api/import/batch/{job_id}")
def get_batch_job(job_id: str):
    job = _batch_jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="批量任务不存在")
    return {"job": job}


@router.post("/api/import/batch/{job_id}/cancel")
def cancel_batch_job(job_id: str):
    job = _batch_jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="批量任务不存在")
    if job["status"] == "running":
        job["cancelRequested"] = True
        job["currentStep"] = "正在等待当前绘本完成后停止..."
    return {"job": job}


@router.post("/api/import/batch-confirm-clean")
async def batch_confirm_clean_drafts():
    """Confirm all pending books that have zero low-confidence pages."""
    with get_conn() as conn:
        rows = conn.execute("SELECT id FROM books_index WHERE review_status = 'pending'").fetchall()
    confirmed_ids: list[str] = []
    skipped_ids: list[str] = []
    for r in rows:
        bid = r["id"]
        try:
            book = read_book_json(bid)
            low_pages = (book.get("alignment") or {}).get("lowConfidencePages") or []
            if low_pages:
                skipped_ids.append(bid)
                continue
            await confirm_book_review(bid)
            confirmed_ids.append(bid)
        except Exception:
            skipped_ids.append(bid)
    return {"confirmedIds": confirmed_ids, "skippedIds": skipped_ids}
