from __future__ import annotations

from typing import Literal, Protocol
from pydantic import BaseModel

WordStatus = Literal["ok", "mispronounced", "missing", "inserted", "unscored"]


class PhoneScore(BaseModel):
    phone: str
    score: float


class WordEval(BaseModel):
    display_index: int | None
    engine_index: int
    word: str
    status: WordStatus
    score: float
    phones: list[PhoneScore] = []


class OverallEval(BaseModel):
    score: float
    accuracy: float
    fluency: float | None = None
    integrity: float


class EvalRequest(BaseModel):
    pcm16k: bytes
    engine_text: str
    display_tokens: list[dict]
    token_map: list[list[int]]
    mode: Literal["word", "sentence"]
    age_group: Literal["3-5", "6-8", "9+"]


class EvalResult(BaseModel):
    provider: Literal["tencent-soe", "iflytek-ise", "mock"]
    overall: OverallEval
    words: list[WordEval]
    raw: dict


class EvalProvider(Protocol):
    async def evaluate(self, req: EvalRequest) -> EvalResult:
        ...
