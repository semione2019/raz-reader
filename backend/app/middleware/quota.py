from __future__ import annotations

import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from fastapi import HTTPException

from ..config import settings
from ..db import get_conn

# Simple in-memory per-IP rate limiter for eval endpoint
_eval_hits: dict[str, deque[float]] = defaultdict(deque)


def today_str() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")


def check_eval_rate_and_quota(client_ip: str, estimated_units: int = 1) -> None:
    now = time.monotonic()
    q = _eval_hits[client_ip]
    while q and now - q[0] > 60.0:
        q.popleft()
    if len(q) >= 30:
        raise HTTPException(status_code=429, detail="操作太频繁，请稍等几秒再试")
    q.append(now)

    today = today_str()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT eval_billed_units FROM daily_usage WHERE date = ?",
            (today,),
        ).fetchone()
        used = row["eval_billed_units"] if row else 0
        if used + estimated_units > settings.daily_eval_quota:
            raise HTTPException(
                status_code=429,
                detail=f"今日评测次数已达上限（{settings.daily_eval_quota} 次），如需调整请在配置中修改 DAILY_EVAL_QUOTA",
            )


def record_usage(eval_calls: int = 0, eval_billed_units: int = 0, llm_calls: int = 0, tts_chars: int = 0) -> None:
    today = today_str()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO daily_usage (date, eval_calls, eval_billed_units, llm_calls, tts_chars)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(date) DO UPDATE SET
                eval_calls = eval_calls + excluded.eval_calls,
                eval_billed_units = eval_billed_units + excluded.eval_billed_units,
                llm_calls = llm_calls + excluded.llm_calls,
                tts_chars = tts_chars + excluded.tts_chars
            """,
            (today, eval_calls, eval_billed_units, llm_calls, tts_chars),
        )


def get_today_usage() -> dict:
    today = today_str()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM daily_usage WHERE date = ?", (today,)).fetchone()
    if not row:
        return {
            "date": today,
            "eval_calls": 0,
            "eval_billed_units": 0,
            "daily_eval_quota": settings.daily_eval_quota,
            "llm_calls": 0,
            "tts_chars": 0,
        }
    d = dict(row)
    d["daily_eval_quota"] = settings.daily_eval_quota
    return d
