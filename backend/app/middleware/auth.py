from __future__ import annotations

import hashlib
import hmac
import time
from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from ..config import settings

COOKIE_NAME = "raz_session"
SESSION_TTL_SEC = 30 * 24 * 3600

EXEMPT_PATHS = {
    "/api/health",
    "/api/auth/login",
    "/api/auth/status",
    "/api/auth/logout",
    "/api/cert/ca.crt",
}

SYNC_KEY_PATHS = {
    "/api/sync/manifest",
    "/api/sync/upload-book",
    "/api/sync/upload-ecdict",
}


def extract_session_token(request: Request) -> str | None:
    auth_header = request.headers.get("Authorization", "").strip()
    if auth_header.lower().startswith("bearer "):
        tok = auth_header[7:].strip()
        if tok:
            return tok
    q_token = request.query_params.get("token", "").strip()
    if q_token:
        return q_token
    return request.cookies.get(COOKIE_NAME)


def is_valid_sync_key(request: Request) -> bool:
    if not settings.sync_api_key.strip():
        return False
    supplied = request.headers.get("X-Sync-Key", "").strip()
    if not supplied:
        return False
    return hmac.compare_digest(supplied, settings.sync_api_key.strip())


def make_session_token() -> str:
    exp = int(time.time()) + SESSION_TTL_SEC
    payload = f"family:{exp}"
    sig = hmac.new(
        settings.session_secret.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{payload}:{sig}"


def verify_session_token(token: str | None) -> bool:
    if not token:
        return False
    parts = token.split(":")
    if len(parts) != 3:
        return False
    role, exp_str, sig = parts
    try:
        exp = int(exp_str)
    except ValueError:
        return False
    if exp < int(time.time()):
        return False
    payload = f"{role}:{exp_str}"
    expected = hmac.new(
        settings.session_secret.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(sig, expected)


class PinAuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if request.method == "OPTIONS":
            return await call_next(request)
        path = request.url.path
        if not path.startswith("/api/"):
            return await call_next(request)
        if path in EXEMPT_PATHS:
            return await call_next(request)
        if path in SYNC_KEY_PATHS and is_valid_sync_key(request):
            return await call_next(request)

        token = extract_session_token(request)
        if not verify_session_token(token):
            return JSONResponse({"detail": "需要家庭 PIN 登录"}, status_code=401)
        return await call_next(request)
