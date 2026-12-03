from __future__ import annotations

import hashlib
import random

from .base import EvalRequest, EvalResult, OverallEval
from .normalizer import map_engine_words_to_display, status_from_score


class MockEvalProvider:
    """Offline/no-key deterministic-feeling demo evaluator for development & UI verification."""

    async def evaluate(self, req: EvalRequest) -> EvalResult:
        seed_int = int(hashlib.sha256(req.pcm16k[:4096] + req.engine_text.encode("utf-8")).hexdigest()[:8], 16)
        rng = random.Random(seed_int)

        raw_words: list[dict] = []
        eng_idx = 0
        for d_idx, tok in enumerate(req.display_tokens):
            if not tok.get("scored", True):
                continue
            ewords = tok.get("engineWords") or [tok["word"]]
            for ew in ewords:
                roll = rng.random()
                if roll < 0.72:
                    score = rng.uniform(82, 97)
                    status = status_from_score(score, req.age_group)
                elif roll < 0.92:
                    score = rng.uniform(54, 78)
                    status = "mispronounced"
                else:
                    score = 0.0
                    status = "missing"
                phones = [
                    {"phone": ch, "score": round(max(15.0, min(99.0, score + rng.uniform(-10, 8))), 1)}
                    for ch in ew[:4]
                ]
                raw_words.append(
                    {
                        "engine_index": eng_idx,
                        "word": ew,
                        "status": status,
                        "score": round(score, 1),
                        "phones": phones,
                    }
                )
                eng_idx += 1

        scored_vals = [w["score"] for w in raw_words if w["status"] != "missing"]
        acc = sum(scored_vals) / len(scored_vals) if scored_vals else 0.0
        integrity = (len(scored_vals) / len(raw_words) * 100.0) if raw_words else 100.0
        fluency = round(rng.uniform(76, 94), 1) if req.mode == "sentence" else None
        overall_score = acc * 0.6 + integrity * 0.25 + ((fluency or acc) * 0.15)

        mapped = map_engine_words_to_display(req, raw_words)
        return EvalResult(
            provider="mock",
            overall=OverallEval(
                score=round(overall_score, 1),
                accuracy=round(acc, 1),
                fluency=fluency,
                integrity=round(integrity, 1),
            ),
            words=mapped,
            raw={"mock": True, "engine_words": raw_words},
        )
