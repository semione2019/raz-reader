from __future__ import annotations

import asyncio
import base64
import re
from pathlib import Path
from typing import Any

import httpx

from ..config import settings
from ..db import get_conn
from ..middleware.quota import record_usage
from ..storage import ensure_data_dirs


def _safe_cache_key(word_key: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "_", word_key.lower()).strip("_") or "word"


def word_audio_cache_path(word_key: str) -> Path:
    cache_dir = ensure_data_dirs() / "word-audio-cache"
    return cache_dir / f"{_safe_cache_key(word_key)}.wav"


def _extract_base_from_exchange(exchange: str) -> str:
    for part in (exchange or "").split("/"):
        if part.startswith("0:") and len(part) > 2:
            return part[2:].strip().lower()
    return ""


def _candidate_stems(low: str) -> list[str]:
    cands = [low]
    if "'" in low:
        cands.append(low.split("'")[0])
    if low.endswith("ies") and len(low) > 4:
        cands.append(low[:-3] + "y")
    if low.endswith("ied") and len(low) > 4:
        cands.append(low[:-3] + "y")
    if low.endswith("es") and len(low) > 3:
        cands.append(low[:-2])
    if low.endswith("s") and len(low) > 2:
        cands.append(low[:-1])
    if low.endswith("ed") and len(low) > 3:
        cands.append(low[:-2])
        cands.append(low[:-1])
    if low.endswith("ing") and len(low) > 4:
        cands.append(low[:-3])
        cands.append(low[:-3] + "e")
    return cands


def lookup_word_card(word: str, sentence_id: str = "", override_key: str = "") -> dict[str, Any]:
    low = word.lower().strip()
    phonetic = ""
    pos = ""
    zh_basic = ""
    gloss = None

    with get_conn() as conn:
        ec = None
        for cand in _candidate_stems(low):
            row = conn.execute("SELECT * FROM ecdict WHERE word = ?", (cand,)).fetchone()
            if row:
                ec = row
                break

        if ec:
            phonetic = (ec["phonetic"] or "").strip()
            pos = (ec["pos"] or "").strip()
            zh_basic = (ec["translation"] or "").strip()
            # If inflected form lacks phonetic, follow 0:<base> in exchange
            if not phonetic and ec["exchange"]:
                base = _extract_base_from_exchange(ec["exchange"])
                if base:
                    base_row = conn.execute("SELECT * FROM ecdict WHERE word = ?", (base,)).fetchone()
                    if base_row:
                        phonetic = (base_row["phonetic"] or "").strip()
                        if not pos:
                            pos = (base_row["pos"] or "").strip()
                        if not zh_basic:
                            zh_basic = (base_row["translation"] or "").strip()

        if sentence_id:
            gloss = conn.execute(
                "SELECT * FROM word_gloss WHERE lemma = ? AND sentence_id = ?",
                (low, sentence_id),
            ).fetchone()

    cache_key = override_key or low
    audio_file = word_audio_cache_path(cache_key)
    has_audio = audio_file.exists()
    audio_url = f"/api/dictionary/audio/{_safe_cache_key(cache_key)}" if has_audio else ""

    return {
        "word": word,
        "lemma": low,
        "phonetic": phonetic,
        "pos": (gloss["pos"] if gloss and gloss["pos"] else pos),
        "zhBasic": zh_basic or "（词典暂未收录）",
        "zhContext": gloss["zh_context"] if gloss else "",
        "audioUrl": audio_url,
    }


async def fill_missing_dict_with_llm(word: str) -> dict[str, str] | None:
    """Fallback lookup via Bailian LLM when a word lacks phonetic or translation in ECDICT, cached back into ecdict."""
    if not settings.bailian_api_key:
        return None
    low = word.lower().strip()
    if not low:
        return None
    from .llm_coach import _get_openai_client
    import json

    prompt = (
        f"请给出英文单词 \"{low}\" 的国际音标（不含斜杠，例如 'reɪnbəʊ）、词性（如 n./v./adj.）和简明中文释义。\n"
        "仅输出合法 JSON：{\"phonetic\": \"...\", \"pos\": \"...\", \"translation\": \"...\"}"
    )

    def _call() -> dict[str, str]:
        client = _get_openai_client()
        kwargs: dict[str, Any] = {}
        if "aliyuncs.com" in settings.bailian_base_url:
            kwargs["extra_body"] = {"enable_thinking": False}
        resp = client.chat.completions.create(
            model=settings.bailian_llm_model,
            messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"},
            temperature=0.0,
            max_tokens=120,
            **kwargs,
        )
        return json.loads((resp.choices[0].message.content or "{}").strip())

    try:
        data = await asyncio.wait_for(asyncio.to_thread(_call), timeout=10.0)
        ph = str(data.get("phonetic", "")).strip().strip("/")
        pos = str(data.get("pos", "")).strip()
        tr = str(data.get("translation", "")).strip()
        if ph or tr:
            with get_conn() as conn:
                conn.execute(
                    """
                    INSERT INTO ecdict (word, phonetic, pos, translation, exchange)
                    VALUES (?, ?, ?, ?, '')
                    ON CONFLICT(word) DO UPDATE SET
                        phonetic=CASE WHEN excluded.phonetic != '' THEN excluded.phonetic ELSE ecdict.phonetic END,
                        pos=CASE WHEN excluded.pos != '' THEN excluded.pos ELSE ecdict.pos END,
                        translation=CASE WHEN excluded.translation != '' THEN excluded.translation ELSE ecdict.translation END
                    """,
                    (low, ph, pos, tr),
                )
            return {"phonetic": ph, "pos": pos, "translation": tr}
    except Exception:
        return None
    return None


async def synthesize_tts_to_path(text: str, target: Path) -> bool:
    """Synthesize text via Alibaba Bailian official Qwen3-TTS API and write atomically to target path."""
    if not settings.bailian_api_key or not text.strip():
        return False
    if target.exists() and target.stat().st_size > 200:
        return True

    target.parent.mkdir(parents=True, exist_ok=True)
    url = settings.bailian_multimodal_url()
    headers = {
        "Authorization": f"Bearer {settings.bailian_api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": settings.bailian_tts_model,
        "input": {"text": text, "voice": settings.bailian_tts_voice},
    }
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            if resp.status_code != 200:
                return False
            data = resp.json()
            audio_info = (data.get("output") or {}).get("audio") or {}
            audio_url = audio_info.get("url")
            audio_b64 = audio_info.get("data")
            raw_bytes = b""
            if audio_b64:
                raw_bytes = base64.b64decode(audio_b64)
            elif audio_url:
                dl = await client.get(audio_url)
                if dl.status_code == 200:
                    raw_bytes = dl.content
            if len(raw_bytes) > 200:
                tmp = target.with_suffix(".wav.tmp")
                tmp.write_bytes(raw_bytes)
                tmp.replace(target)
                record_usage(tts_chars=len(text))
                return True
    except Exception:
        return False
    return False


async def synthesize_word_tts_bailian(text: str, out_key: str) -> bool:
    """Synthesize a single word via Alibaba Bailian official Qwen3-TTS API and cache locally."""
    return await synthesize_tts_to_path(text, word_audio_cache_path(out_key))


async def pregenerate_book_assets(book_data: dict[str, Any]) -> dict[str, int]:
    """During import confirmation: batch pre-generate word TTS audio & per-page contextual glosses."""
    pages = [p for p in book_data.get("pages", []) if p.get("pageType") == "content"]
    overrides = book_data.get("wordAudioOverrides") or {}

    unique_words: dict[str, str] = {}
    for p in pages:
        for s in p.get("sentences", []):
            for t in s.get("tokens", []):
                lemma = t["lemma"]
                if lemma not in unique_words:
                    unique_words[lemma] = t["word"]

    # 1. Batch TTS (capped concurrency)
    tts_generated = 0
    if settings.bailian_api_key:
        sem = asyncio.Semaphore(4)

        async def _gen_one(lemma: str, surface: str) -> int:
            async with sem:
                cache_key = overrides.get(lemma, lemma)
                # For polyphone overrides like read_past, give context hint if needed
                speak_text = surface
                if cache_key == "read_past":
                    speak_text = "red"
                elif cache_key == "wind_verb":
                    speak_text = "whined"
                ok = await synthesize_word_tts_bailian(speak_text, cache_key)
                return 1 if ok else 0

        results = await asyncio.gather(*(_gen_one(k, v) for k, v in unique_words.items()))
        tts_generated = sum(results)

    # 2. Batch per-page contextual glosses
    from .llm_coach import batch_generate_page_glosses

    gloss_count = 0
    for p in pages:
        sents = p.get("sentences", [])
        if not sents:
            continue
        page_text = " ".join(s["text"] for s in sents)
        lemmas = [t["lemma"] for s in sents for t in s.get("tokens", [])]
        gloss_map = await batch_generate_page_glosses(page_text, lemmas)
        if gloss_map:
            with get_conn() as conn:
                for s in sents:
                    for t in s.get("tokens", []):
                        g = gloss_map.get(t["lemma"])
                        if isinstance(g, dict) and g.get("zh_context"):
                            conn.execute(
                                """
                                INSERT INTO word_gloss (lemma, sentence_id, pos, zh_basic, zh_context)
                                VALUES (?, ?, ?, '', ?)
                                ON CONFLICT(lemma, sentence_id) DO UPDATE SET
                                    pos=excluded.pos,
                                    zh_context=excluded.zh_context
                                """,
                                (t["lemma"], s["id"], str(g.get("pos", "")), str(g.get("zh_context", ""))),
                            )
                            gloss_count += 1

    return {"tts_generated": tts_generated, "gloss_generated": gloss_count}
