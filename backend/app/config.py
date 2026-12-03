from __future__ import annotations

import os
from pathlib import Path
from typing import Literal
from pydantic_settings import BaseSettings, SettingsConfigDict


BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_host: str = "0.0.0.0"
    app_port: int = 8443
    server_mode: Literal["full", "runtime"] = "full"
    cors_origins: str = "https://localhost,capacitor://localhost,http://localhost,http://localhost:5173"
    family_pin: str = "1234"
    session_secret: str = "raz-reader-dev-secret-change-me"
    sync_api_key: str = ""
    remote_server_url: str = ""
    daily_eval_quota: int = 200
    recording_retention_days: int = 90

    # 分号分隔的本地导入白名单根目录
    import_root: str = r"D:\J"
    data_dir: str = str(PROJECT_DIR / "data")

    eval_provider: Literal["mock", "tencent-soe", "iflytek-ise"] = "mock"

    # 腾讯云智聆口语评测（新版 Product 1774）
    tencent_app_id: str = ""
    tencent_secret_id: str = ""
    tencent_secret_key: str = ""

    # 科大讯飞语音评测（流式版 ISE）
    iflytek_app_id: str = ""
    iflytek_api_key: str = ""
    iflytek_api_secret: str = ""

    # 阿里云百炼（OpenAI 兼容接口）
    bailian_api_key: str = ""
    bailian_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    bailian_llm_model: str = "qwen-turbo"
    bailian_vl_model: str = "qwen-vl-plus"
    bailian_tts_model: str = "qwen3-tts-flash"
    bailian_tts_voice: str = "Cherry"

    def bailian_multimodal_url(self) -> str:
        from urllib.parse import urlparse
        parsed = urlparse(self.bailian_base_url)
        host = parsed.netloc or "dashscope.aliyuncs.com"
        scheme = parsed.scheme or "https"
        return f"{scheme}://{host}/api/v1/services/aigc/multimodal-generation/generation"

    def resolved_data_dir(self) -> Path:
        p = Path(self.data_dir)
        if not p.is_absolute():
            p = (BACKEND_DIR / p).resolve()
        return p

    def import_roots(self) -> list[Path]:
        roots = []
        for item in self.import_root.split(";"):
            item = item.strip()
            if item:
                roots.append(Path(item).resolve())
        return roots

    def cors_origin_list(self) -> list[str]:
        origins: list[str] = []
        for item in self.cors_origins.split(","):
            s = item.strip()
            if s:
                origins.append(s)
        return origins

    def is_path_allowed(self, target: str | Path) -> bool:
        try:
            resolved = Path(target).resolve()
        except OSError:
            return False
        for root in self.import_roots():
            if resolved == root or root in resolved.parents:
                return True
        return False


settings = Settings()

AGE_THRESHOLDS = {
    "3-5": {"score_coeff": 1.0, "green": 75.0, "orange": 50.0},
    "6-8": {"score_coeff": 1.5, "green": 80.0, "orange": 55.0},
    "9+": {"score_coeff": 2.0, "green": 85.0, "orange": 60.0},
}
