from __future__ import annotations

import difflib
import os
import re
from pathlib import Path
from typing import Any
import numpy as np

from ..audio_io import resample_audio_file_to_16k_mono

# Use hf-mirror & disable XET by default in mainland China so faster-whisper downloads cleanly
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

_whisper_model = None


def _get_whisper_model():
    global _whisper_model
    if _whisper_model is None:
        from faster_whisper import WhisperModel
        _whisper_model = WhisperModel("tiny.en", device="cpu", compute_type="int8", cpu_threads=4)
    return _whisper_model


def _norm_word(w: str) -> str:
    return re.sub(r"[^a-z0-9']+", "", w.lower().replace("’", "'"))


def _align_units_with_asr(
    asr_words: list[tuple[str, float, float]],
    unit_texts: list[str],
    total_dur: float,
    min_start_sec: float = 0.0,
) -> list[dict[str, Any]]:
    flat_words: list[str] = []
    unit_ranges: list[tuple[int, int]] = []
    for txt in unit_texts:
        st = len(flat_words)
        for raw in txt.split():
            nw = _norm_word(raw)
            if nw:
                flat_words.append(nw)
        ed = len(flat_words)
        unit_ranges.append((st, ed))

    asr_norms = [x[0] for x in asr_words]
    # Limit ASR search window to words starting at or after min_start_sec
    start_asr_offset = 0
    for idx, (_w, st_t, _ed_t) in enumerate(asr_words):
        if st_t >= min_start_sec - 0.1:
            start_asr_offset = idx
            break

    sub_asr = asr_words[start_asr_offset:]
    sub_norms = asr_norms[start_asr_offset:]
    matcher = difflib.SequenceMatcher(None, flat_words, sub_norms, autojunk=False)
    word_to_asr: dict[int, int] = {}
    for block in matcher.get_matching_blocks():
        for k in range(block.size):
            word_to_asr[block.a + k] = start_asr_offset + block.b + k

    bounds: list[dict[str, Any]] = []
    for u_st, u_ed in unit_ranges:
        count = max(1, u_ed - u_st)
        matched = [(ui, word_to_asr[ui]) for ui in range(u_st, u_ed) if ui in word_to_asr]
        if matched:
            first_ui, first_ai = matched[0]
            last_ui, last_ai = matched[-1]
            start_sec = asr_words[first_ai][1] - (first_ui - u_st) * 0.35
            end_sec = asr_words[last_ai][2] + (u_ed - 1 - last_ui) * 0.35
            conf = len(matched) / count
        else:
            start_sec = min_start_sec
            end_sec = min_start_sec
            conf = 0.25

        bounds.append(
            {
                "startSec": max(min_start_sec, start_sec),
                "endSec": min(total_dur, end_sec),
                "confidence": round(min(0.99, max(0.2, conf)), 2),
                "matched": len(matched),
            }
        )

    for i, b in enumerate(bounds):
        if b["matched"] == 0:
            prev_end = bounds[i - 1]["endSec"] if i > 0 else min_start_sec
            next_start = total_dur
            for j in range(i + 1, len(bounds)):
                if bounds[j]["matched"] > 0:
                    next_start = bounds[j]["startSec"]
                    break
            b["startSec"] = prev_end + 0.05
            b["endSec"] = max(b["startSec"] + 0.6, next_start - 0.05)

    for i, b in enumerate(bounds):
        prev_end = bounds[i - 1]["endSec"] if i > 0 else min_start_sec
        next_start = bounds[i + 1]["startSec"] if i + 1 < len(bounds) else total_dur
        b["startSec"] = max(min_start_sec, max(prev_end + 0.02 if i > 0 else min_start_sec, b["startSec"] - 0.22))
        b["endSec"] = min(total_dur, min(next_start - 0.02 if i + 1 < len(bounds) else total_dur, b["endSec"] + 0.22))

    for i in range(len(bounds) - 1):
        cur = bounds[i]
        nxt = bounds[i + 1]
        if cur["endSec"] > nxt["startSec"]:
            mid = (cur["endSec"] + nxt["startSec"]) / 2.0
            cur["endSec"] = mid - 0.02
            nxt["startSec"] = mid + 0.02

    for b in bounds:
        b["startSec"] = round(max(0.0, b["startSec"]), 2)
        b["endSec"] = round(max(b["startSec"] + 0.3, b["endSec"]), 2)
        del b["matched"]

    return bounds


def align_pages_and_sentences_with_whisper(
    audio_path: str | Path,
    page_sentence_texts: list[list[str]],
    has_cover_intro: bool = True,
) -> dict[str, Any]:
    """Align cover intro + every content page + every individual sentence using faster-whisper word timestamps.
    Returns:
      {
        "cover": {"startSec": float, "endSec": float, "confidence": float} | None,
        "pages": [{"startSec": float, "endSec": float, "confidence": float, "sentences": [{"startSec", "endSec"}...]}]
      }
    """
    model = _get_whisper_model()
    pcm16, _ = resample_audio_file_to_16k_mono(audio_path)
    audio_f32 = pcm16.astype(np.float32) / 32768.0
    segments, info = model.transcribe(
        audio_f32,
        language="en",
        word_timestamps=True,
        vad_filter=False,
        beam_size=1,
    )

    asr_words: list[tuple[str, float, float]] = []
    for seg in segments:
        if not seg.words:
            continue
        for w in seg.words:
            nw = _norm_word(w.word)
            if nw:
                asr_words.append((nw, float(w.start), float(w.end)))

    if not asr_words:
        raise RuntimeError("Whisper 未检测到有效英文语音")

    total_dur = float(info.duration or asr_words[-1][2])

    # Align pages first
    page_texts = [" ".join(sents) for sents in page_sentence_texts]
    page_bounds = _align_units_with_asr(asr_words, page_texts, total_dur, min_start_sec=0.0)

    # Cover intro: spans from start of audio (first spoken word or 0.0) up to right before first content page
    cover_bound = None
    if has_cover_intro and page_bounds:
        first_content_start = page_bounds[0]["startSec"]
        if first_content_start > 0.8:
            intro_words = [w for w in asr_words if w[2] <= first_content_start + 0.15]
            c_start = max(0.0, round((intro_words[0][1] - 0.15) if intro_words else 0.0, 2))
            c_end = round(max(c_start + 0.4, min(first_content_start - 0.04, (intro_words[-1][2] + 0.2) if intro_words else first_content_start - 0.04)), 2)
            cover_bound = {"startSec": c_start, "endSec": c_end, "confidence": 0.95}

    # Align individual sentences strictly inside each page's [startSec, endSec] window
    pages_out: list[dict[str, Any]] = []
    for pb, sents in zip(page_bounds, page_sentence_texts):
        if len(sents) <= 1:
            sent_bounds = [{"startSec": pb["startSec"], "endSec": pb["endSec"]}] if sents else []
        else:
            page_asr = [w for w in asr_words if w[2] >= pb["startSec"] - 0.1 and w[1] <= pb["endSec"] + 0.1]
            if page_asr:
                sb_list = _align_units_with_asr(
                    page_asr,
                    sents,
                    total_dur=pb["endSec"],
                    min_start_sec=pb["startSec"],
                )
                # Ensure first sentence starts at page start and last sentence ends at page end
                sb_list[0]["startSec"] = pb["startSec"]
                sb_list[-1]["endSec"] = pb["endSec"]
                sent_bounds = [{"startSec": s["startSec"], "endSec": s["endSec"]} for s in sb_list]
            else:
                sent_bounds = distribute_sentences_proportionally(sents, pb["startSec"], pb["endSec"])
        pages_out.append({**pb, "sentences": sent_bounds})

    return {"cover": cover_bound, "pages": pages_out}


def distribute_sentences_proportionally(sents: list[str], start_sec: float, end_sec: float) -> list[dict[str, float]]:
    if not sents:
        return []
    if len(sents) == 1:
        return [{"startSec": round(start_sec, 2), "endSec": round(end_sec, 2)}]
    wcs = [max(1, len(s.split())) for s in sents]
    total_wc = sum(wcs)
    span = max(0.3, end_sec - start_sec)
    cur = start_sec
    out: list[dict[str, float]] = []
    for i, wc in enumerate(wcs):
        nxt = end_sec if i == len(wcs) - 1 else cur + span * (wc / total_wc)
        out.append({"startSec": round(cur, 2), "endSec": round(nxt, 2)})
        cur = nxt
    return out


# Backward-compatible wrapper
def align_pages_with_whisper(audio_path: str | Path, page_texts: list[str]) -> list[dict[str, Any]]:
    res = align_pages_and_sentences_with_whisper(audio_path, [[t] for t in page_texts], has_cover_intro=False)
    return [{"startSec": p["startSec"], "endSec": p["endSec"], "confidence": p["confidence"]} for p in res["pages"]]
