from __future__ import annotations

from fastapi import APIRouter, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from ..cert_helper import ensure_https_certs, get_lan_ips
from ..config import settings
from ..middleware.auth import (
    COOKIE_NAME,
    SESSION_TTL_SEC,
    extract_session_token,
    make_session_token,
    verify_session_token,
)

router = APIRouter(tags=["auth"])


class LoginReq(BaseModel):
    pin: str


@router.get("/api/health")
def health():
    ips = get_lan_ips()
    urls = [f"https://{ip}:{settings.app_port}" for ip in ips]
    return {
        "ok": True,
        "provider": settings.eval_provider,
        "hasBailian": bool(settings.bailian_api_key),
        "serverMode": settings.server_mode,
        "hasRemoteSync": bool(settings.remote_server_url.strip()),
        "lanUrls": urls,
    }


@router.get("/api/auth/status")
def auth_status(request: Request):
    token = extract_session_token(request)
    return {"authenticated": verify_session_token(token)}


@router.post("/api/auth/login")
def login(body: LoginReq, request: Request, response: Response):
    if body.pin.strip() != settings.family_pin:
        return JSONResponse({"detail": "家庭 PIN 不正确"}, status_code=403)
    token = make_session_token()
    is_https = request.url.scheme == "https"
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=SESSION_TTL_SEC,
        httponly=True,
        samesite="lax",
        secure=is_https,
    )
    return {"ok": True, "token": token}


@router.post("/api/auth/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE_NAME)
    return {"ok": True}


@router.get("/api/cert/ca.crt")
def download_root_ca():
    _, _, ca_path = ensure_https_certs()
    return FileResponse(
        path=str(ca_path),
        media_type="application/x-x509-ca-cert",
        filename="raz-reader-root-ca.crt",
    )
