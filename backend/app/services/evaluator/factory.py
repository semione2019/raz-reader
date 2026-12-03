from __future__ import annotations

from ...config import settings
from .base import EvalProvider
from .iflytek_ise import IFlytekISEProvider
from .mock import MockEvalProvider
from .tencent_soe import TencentSOEProvider


def get_eval_provider(override: str | None = None) -> EvalProvider:
    name = (override or settings.eval_provider or "mock").lower()
    if name == "tencent-soe":
        if settings.tencent_app_id and settings.tencent_secret_id and settings.tencent_secret_key:
            return TencentSOEProvider()
        return MockEvalProvider()
    if name == "iflytek-ise":
        if settings.iflytek_app_id and settings.iflytek_api_key and settings.iflytek_api_secret:
            return IFlytekISEProvider()
        return MockEvalProvider()
    return MockEvalProvider()
