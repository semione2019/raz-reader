from __future__ import annotations

import asyncio
import json
import math
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse

from ..config import settings
from ..db import get_conn
from ..middleware.quota import check_eval_rate_and_quota, record_usage
from ..services.audio_io import resample_bytes_to_16k_pcm_and_wav
from ..services.dict_service import synthesize_tts_to_path
from ..services.evaluator.base import EvalRequest
from ..services.evaluator.factory import get_eval_provider
from ..services.evaluator.normalizer import color_tier, compute_stars
from ..services.llm_coach import generate_llm_tip
from ..storage import ensure_data_dirs, read_book_json

router = APIRouter(tags=["assessments"])

# Track active async tip & tip-audio tasks so SSE subscribers receive both cleanly
_tip_tasks: dict[str, asyncio.Task[str]] = {}
_tip_audio_tasks: dict[str, asyncio.Task[bool]] = {}


def _find_sentence(book: dict[str, Any], sentence_id: str) -> tuple[dict[str, Any], dict[str, Any]] | tuple[None, None]:
    for p in book.get("pages", []):
        for s in p.get("sentences", []):
            if s["id"] == sentence_id:
                return p, s
    return None, None


def _update_book_best_stars(book_id: str) -> float:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT page_number, sentence_id, overall_json
            FROM attempts
            WHERE book_id = ? AND profile_id = 'default' AND stale = 0
            """,
            (book_id,),
        ).fetchall()

        best_per_page: dict[int, float] = {}
        for r in rows:
            overall = json.loads(r["overall_json"])
            stars = compute_stars(float(overall.get("score", 0.0)))
            pn = int(r["page_number"])
            if pn not in best_per_page or stars > best_per_page[pn]:
                best_per_page[pn] = stars

        avg_stars = 0.0
        if best_per_page:
            raw_avg = sum(best_per_page.values()) / len(best_per_page)
            avg_stars = round(raw_avg * 2.0) / 2.0

        now = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
        conn.execute(
            """
            INSERT INTO progress (profile_id, book_id, last_page, best_stars, updated_at)
            VALUES ('default', ?, 1, ?, ?)
            ON CONFLICT(profile_id, book_id) DO UPDATE SET
                best_stars = excluded.best_stars,
                updated_at = excluded.updated_at
            """,
            (book_id, avg_stars, now),
        )
    return avg_stars


@router.post("/api/assessments")
async def create_assessment(
    request: Request,
    audio: UploadFile = File(...),
    bookId: str = Form(...),
    sentenceId: str = Form(...),
    ageGroup: str = Form("6-8"),
    providerOverride: str = Form(""),
):
    try:
        book = read_book_json(bookId)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="绘本不存在")

    if (book.get("review") or {}).get("status") != "confirmed":
        raise HTTPException(status_code=403, detail="绘本尚未通过家长文本校对门禁，暂不可评测")

    page, sentence = _find_sentence(book, sentenceId)
    if not page or not sentence:
        raise HTTPException(status_code=404, detail="句子不存在")

    scored_word_count = sum(
        len(t.get("engineWords") or [t["word"]])
        for t in sentence.get("tokens", [])
        if t.get("scored", True)
    )
    billed_units = max(1, math.ceil(scored_word_count / 20))
    client_ip = request.client.host if request.client else "unknown"
    check_eval_rate_and_quota(client_ip, estimated_units=billed_units)

    raw_audio = await audio.read()
    if len(raw_audio) < 100:
        raise HTTPException(status_code=400, detail="录音数据过短，请再试一次")

    try:
        pcm16k, wav16k, dur_sec = await asyncio.to_thread(resample_bytes_to_16k_pcm_and_wav, raw_audio)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"录音解码重采样失败: {exc}")

    if dur_sec < 0.25:
        raise HTTPException(status_code=400, detail="录音时间太短，请按住说完再松开")

    eval_age = ageGroup if ageGroup in ("3-5", "6-8", "9+") else "6-8"
    eval_req = EvalRequest(
        pcm16k=pcm16k,
        engine_text=sentence["engineText"],
        display_tokens=sentence["tokens"],
        token_map=sentence["tokenMap"],
        mode=sentence.get("evalMode", "sentence"),
        age_group=eval_age,
    )

    provider = get_eval_provider(providerOverride or None)
    try:
        result = await provider.evaluate(eval_req)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"口语评测服务调用失败: {exc}")

    record_usage(eval_calls=1, eval_billed_units=billed_units)

    attempt_id = uuid.uuid4().hex[:16]
    today_dir = ensure_data_dirs() / "recordings" / datetime.now().strftime("%Y-%m-%d")
    today_dir.mkdir(parents=True, exist_ok=True)
    rec_path = today_dir / f"{attempt_id}.wav"
    rec_path.write_bytes(wav16k)
    rel_rec = str(rec_path.relative_to(ensure_data_dirs())).replace("\\", "/")

    words_serialized = []
    for w in result.words:
        wd = w.model_dump()
        wd["tier"] = color_tier(w.score, w.status, eval_age)
        words_serialized.append(wd)

    overall_dict = result.overall.model_dump()
    overall_dict["stars"] = compute_stars(result.overall.score)

    now_iso = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO attempts (
                id, profile_id, book_id, page_number, sentence_id, content_hash,
                provider, eval_mode, overall_json, words_json, raw_json, recording_path, ai_tip, stale, created_at
            ) VALUES (?, 'default', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', 0, ?)
            """,
            (
                attempt_id,
                bookId,
                page["pageNumber"],
                sentenceId,
                sentence["contentHash"],
                result.provider,
                eval_req.mode,
                json.dumps(overall_dict, ensure_ascii=False),
                json.dumps(words_serialized, ensure_ascii=False),
                json.dumps(result.raw, ensure_ascii=False),
                rel_rec,
                now_iso,
            ),
        )

    best_stars = _update_book_best_stars(bookId)

    # Launch async LLM coach text task + TTS voice task without blocking report response
    tip_wav_path = today_dir / f"{attempt_id}_tip.wav"

    async def _run_tip() -> str:
        tip = await generate_llm_tip(sentence["text"], words_serialized, result.overall.score, eval_age)
        with get_conn() as conn:
            conn.execute("UPDATE attempts SET ai_tip = ? WHERE id = ?", (tip, attempt_id))
        return tip

    async def _run_tip_audio(tip_task: asyncio.Task[str]) -> bool:
        tip = await tip_task
        if not settings.bailian_api_key or not tip.strip():
            return False
        return await synthesize_tts_to_path(tip, tip_wav_path)

    tip_task = asyncio.create_task(_run_tip())
    _tip_tasks[attempt_id] = tip_task
    _tip_audio_tasks[attempt_id] = asyncio.create_task(_run_tip_audio(tip_task))

    return {
        "attemptId": attempt_id,
        "provider": result.provider,
        "evalMode": eval_req.mode,
        "overall": overall_dict,
        "words": words_serialized,
        "recordingUrl": f"/api/assessments/{attempt_id}/recording",
        "bookBestStars": best_stars,
        "createdAt": now_iso,
    }


@router.get("/api/assessments/{attempt_id}/tip-stream")
async def stream_ai_tip(attempt_id: str):
    async def _event_gen():
        task = _tip_tasks.get(attempt_id)
        if task is not None:
            try:
                tip = await asyncio.wait_for(task, timeout=14.0)
            except Exception:
                tip = "请对照原音重新跟读标红单词，注意口型和音节清晰度。"
            finally:
                _tip_tasks.pop(attempt_id, None)
        else:
            with get_conn() as conn:
                row = conn.execute("SELECT ai_tip FROM attempts WHERE id = ?", (attempt_id,)).fetchone()
            tip = (row["ai_tip"] if row and row["ai_tip"] else "暂无详细点评，请先听原音后再逐词跟读。")

        payload = json.dumps({"attemptId": attempt_id, "tip": tip, "hasTts": bool(settings.bailian_api_key)}, ensure_ascii=False)
        yield f"event: tip\ndata: {payload}\n\n"

        audio_task = _tip_audio_tasks.get(attempt_id)
        audio_ok = False
        if audio_task is not None:
            try:
                audio_ok = await asyncio.wait_for(audio_task, timeout=45.0)
            except Exception:
                audio_ok = False
            finally:
                _tip_audio_tasks.pop(attempt_id, None)
        else:
            with get_conn() as conn:
                row = conn.execute("SELECT recording_path FROM attempts WHERE id = ?", (attempt_id,)).fetchone()
            if row and row["recording_path"]:
                tip_wav = (ensure_data_dirs() / row["recording_path"]).with_name(f"{attempt_id}_tip.wav")
                audio_ok = tip_wav.is_file()

        audio_payload = json.dumps(
            {
                "attemptId": attempt_id,
                "tipAudioUrl": f"/api/assessments/{attempt_id}/tip-audio" if audio_ok else "",
            },
            ensure_ascii=False,
        )
        yield f"event: tip_audio\ndata: {audio_payload}\n\n"

    return StreamingResponse(_event_gen(), media_type="text/event-stream")


@router.get("/api/assessments/{attempt_id}/tip-audio")
async def get_tip_audio(attempt_id: str):
    with get_conn() as conn:
        row = conn.execute("SELECT recording_path, ai_tip FROM attempts WHERE id = ?", (attempt_id,)).fetchone()
    if not row or not row["recording_path"]:
        raise HTTPException(status_code=404, detail="点评记录不存在")
    rec_file = ensure_data_dirs() / row["recording_path"]
    tip_wav = rec_file.with_name(f"{attempt_id}_tip.wav").resolve()
    if not tip_wav.is_file() and row["ai_tip"] and settings.bailian_api_key:
        await synthesize_tts_to_path(row["ai_tip"], tip_wav)
    if not tip_wav.is_file():
        raise HTTPException(status_code=404, detail="点评语音尚未生成")
    return FileResponse(path=str(tip_wav), media_type="audio/wav")


@router.get("/api/assessments/{attempt_id}/recording")
def get_assessment_recording(attempt_id: str):
    with get_conn() as conn:
        row = conn.execute("SELECT recording_path FROM attempts WHERE id = ?", (attempt_id,)).fetchone()
    if not row or not row["recording_path"]:
        raise HTTPException(status_code=404, detail="录音不存在")
    target = (ensure_data_dirs() / row["recording_path"]).resolve()
    if not target.is_file():
        raise HTTPException(status_code=404, detail="录音文件已过期或被清理")
    return FileResponse(path=str(target), media_type="audio/wav")
