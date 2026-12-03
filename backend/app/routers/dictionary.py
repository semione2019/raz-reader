from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from ..services.dict_service import (
    fill_missing_dict_with_llm,
    lookup_word_card,
    synthesize_word_tts_bailian,
    word_audio_cache_path,
)

router = APIRouter(tags=["dictionary"])


@router.get("/api/dictionary/lookup")
async def lookup_word(word: str, sentence_id: str = "", override_key: str = ""):
    card = lookup_word_card(word, sentence_id=sentence_id, override_key=override_key)
    if not card["phonetic"] or card["zhBasic"] == "（词典暂未收录）":
        filled = await fill_missing_dict_with_llm(word)
        if filled:
            card = lookup_word_card(word, sentence_id=sentence_id, override_key=override_key)
    # Fallback lazy synthesis only if not cached at import time and Bailian key exists
    if not card["audioUrl"]:
        cache_key = override_key or word.lower().strip()
        ok = await synthesize_word_tts_bailian(word, cache_key)
        if ok:
            card = lookup_word_card(word, sentence_id=sentence_id, override_key=override_key)
    return card


@router.get("/api/dictionary/audio/{cache_key}")
def serve_word_audio(cache_key: str):
    path = word_audio_cache_path(cache_key)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="单词发音缓存不存在")
    return FileResponse(path=str(path), media_type="audio/wav")
