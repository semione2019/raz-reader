from __future__ import annotations

import uvicorn

from app.cert_helper import ensure_https_certs, get_lan_ips
from app.config import settings


def main() -> None:
    cert_path, key_path, ca_path = ensure_https_certs()
    ips = get_lan_ips()
    print("=" * 60)
    print("RAZ Reader HTTPS 服务已就绪")
    print(f"本地访问:   https://localhost:{settings.app_port}")
    for ip in ips:
        if ip != "127.0.0.1":
            print(f"局域网访问: https://{ip}:{settings.app_port}")
    print(f"iPad 根证书下载: /api/cert/ca.crt (本地路径: {ca_path})")
    print(f"默认家庭 PIN: {settings.family_pin}")
    print("=" * 60)

    uvicorn.run(
        "app.main:app",
        host=settings.app_host,
        port=settings.app_port,
        ssl_certfile=str(cert_path),
        ssl_keyfile=str(key_path),
        reload=False,
    )


if __name__ == "__main__":
    main()
