from __future__ import annotations

from ...config import AGE_THRESHOLDS
from .base import EvalRequest, OverallEval, PhoneScore, WordEval, WordStatus


def status_from_score(score: float, age_group: str) -> WordStatus:
    cfg = AGE_THRESHOLDS.get(age_group, AGE_THRESHOLDS["6-8"])
    if score >= cfg["green"]:
        return "ok"
    return "mispronounced"


def color_tier(score: float, status: WordStatus, age_group: str) -> str:
    if status == "unscored":
        return "unscored"
    if status == "missing":
        return "missing"
    if status == "inserted":
        return "inserted"
    cfg = AGE_THRESHOLDS.get(age_group, AGE_THRESHOLDS["6-8"])
    if score >= cfg["green"]:
        return "green"
    if score >= cfg["orange"]:
        return "orange"
    return "red"


def compute_stars(score: float) -> float:
    if score >= 90:
        return 5.0
    if score >= 82:
        return 4.5
    if score >= 74:
        return 4.0
    if score >= 65:
        return 3.5
    if score >= 55:
        return 3.0
    if score >= 45:
        return 2.5
    if score >= 35:
        return 2.0
    return 1.5 if score >= 20 else 1.0


def map_engine_words_to_display(
    req: EvalRequest,
    engine_words: list[dict],
) -> list[WordEval]:
    """Map engine-indexed word results back onto display_tokens using token_map (handles 1:N like numbers and unscored words),
    plus append any inserted words with display_index=None.
    """
    by_eng_idx: dict[int, dict] = {}
    inserted_items: list[dict] = []

    cursor = 0
    for item in engine_words:
        if item.get("status") == "inserted":
            inserted_items.append(item)
            continue
        idx = item.get("engine_index", cursor)
        by_eng_idx[idx] = item
        cursor += 1

    out: list[WordEval] = []
    for d_idx, tok in enumerate(req.display_tokens):
        if not tok.get("scored", True):
            out.append(
                WordEval(
                    display_index=d_idx,
                    engine_index=-1,
                    word=tok["word"],
                    status="unscored",
                    score=100.0,
                    phones=[],
                )
            )
            continue

        mapped_idxs = req.token_map[d_idx] if d_idx < len(req.token_map) else []
        matched = [by_eng_idx[ei] for ei in mapped_idxs if ei in by_eng_idx]
        if not matched:
            out.append(
                WordEval(
                    display_index=d_idx,
                    engine_index=mapped_idxs[0] if mapped_idxs else -1,
                    word=tok["word"],
                    status="missing",
                    score=0.0,
                    phones=[],
                )
            )
            continue

        # Aggregate 1:N mapped engine words using minimum score and union of phones
        statuses = [m["status"] for m in matched]
        min_score = min(float(m.get("score", 0.0)) for m in matched)
        merged_phones: list[PhoneScore] = []
        for m in matched:
            for p in m.get("phones", []):
                merged_phones.append(PhoneScore(phone=p["phone"], score=float(p["score"])))

        if all(s == "missing" for s in statuses):
            final_status: WordStatus = "missing"
        elif any(s == "missing" for s in statuses) or any(s == "mispronounced" for s in statuses):
            final_status = "mispronounced"
        else:
            final_status = status_from_score(min_score, req.age_group)

        out.append(
            WordEval(
                display_index=d_idx,
                engine_index=mapped_idxs[0],
                word=tok["word"],
                status=final_status,
                score=round(min_score, 1),
                phones=merged_phones,
            )
        )

    for ins in inserted_items:
        out.append(
            WordEval(
                display_index=None,
                engine_index=int(ins.get("engine_index", -1)),
                word=str(ins.get("word", "")),
                status="inserted",
                score=0.0,
                phones=[],
            )
        )

    return out
