"""CLI tool to incrementally sync local parsed RAZ books (and optionally ECDICT) to ZSpace NAS or cloud server."""
from __future__ import annotations

import argparse
import gzip
import io
import json
import sys
from pathlib import Path

import httpx

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.config import settings  # noqa: E402
from app.db import get_conn  # noqa: E402
from app.routers.sync import build_book_package_bytes  # noqa: E402


def _auth_headers(client: httpx.Client, remote_url: str, sync_key: str, pin: str) -> dict[str, str]:
    if sync_key:
        return {"X-Sync-Key": sync_key}
    resp = client.post(f"{remote_url}/api/auth/login", json={"pin": pin})
    resp.raise_for_status()
    tok = resp.json().get("token", "")
    return {"Authorization": f"Bearer {tok}"} if tok else {}


def _export_ecdict_jsonl_gz() -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb") as gz, get_conn() as conn:
        cursor = conn.execute("SELECT word, phonetic, pos, translation, exchange FROM ecdict")
        for row in cursor:
            line = json.dumps(
                {
                    "word": row["word"],
                    "phonetic": row["phonetic"],
                    "pos": row["pos"],
                    "translation": row["translation"],
                    "exchange": row["exchange"],
                },
                ensure_ascii=False,
            )
            gz.write((line + "\n").encode("utf-8"))
    return buf.getvalue()


def main() -> None:
    parser = argparse.ArgumentParser(description="增量同步本地绘本到极空间 NAS / 云端服务器")
    parser.add_argument("--remote", default=settings.remote_server_url, help="目标服务器地址，如 http://192.168.1.200:8000")
    parser.add_argument("--sync-key", default=settings.sync_api_key, help="SYNC_API_KEY（留空则使用 PIN 登录）")
    parser.add_argument("--pin", default=settings.family_pin, help="家庭 PIN（未配置 sync-key 时使用）")
    parser.add_argument("--all", action="store_true", help="强制全量重传所有绘本（包含未修改项）")
    parser.add_argument("--include-pending", action="store_true", help="同时包含未校对确认的草稿绘本")
    parser.add_argument("--init-ecdict", action="store_true", help="同步本地完整 ECDICT 词典到远端（首次部署建议开启）")
    args = parser.parse_args()

    remote_url = (args.remote or "").strip().rstrip("/")
    if not remote_url:
        print("错误：请通过 --remote 或 backend/.env 中 REMOTE_SERVER_URL 指定目标服务器地址，例如 http://192.168.1.200:8000")
        sys.exit(1)

    with get_conn() as conn:
        local_books = [dict(r) for r in conn.execute("SELECT * FROM books_index ORDER BY level ASC, title ASC").fetchall()]
        ecdict_cnt = int(conn.execute("SELECT COUNT(*) FROM ecdict").fetchone()[0])

    with httpx.Client(timeout=180.0, verify=False) as client:
        headers = _auth_headers(client, remote_url, args.sync_key, args.pin)
        manifest_resp = client.get(f"{remote_url}/api/sync/manifest", headers=headers)
        manifest_resp.raise_for_status()
        manifest = manifest_resp.json()
        remote_map = {b["id"]: b for b in manifest.get("books", [])}
        remote_ecdict = int(manifest.get("ecdictCount", 0))
        print(f"远端已有绘本 {len(remote_map)} 本，词典词条 {remote_ecdict} 条。")

        if args.init_ecdict or (ecdict_cnt > 1000 and remote_ecdict < 1000):
            print(f"正在打包并上传本地 ECDICT 词典（共 {ecdict_cnt} 条）...")
            ec_bytes = _export_ecdict_jsonl_gz()
            print(f"词典压缩体积：{len(ec_bytes) / (1024 * 1024):.2f} MB，开始上传...")
            r_ec = client.post(
                f"{remote_url}/api/sync/upload-ecdict",
                headers=headers,
                files={"file": ("ecdict.jsonl.gz", ec_bytes, "application/gzip")},
            )
            r_ec.raise_for_status()
            print("词典同步完成：", r_ec.json())

        synced = 0
        skipped = 0
        for b in local_books:
            bid = b["id"]
            if not args.include_pending and b.get("review_status") != "confirmed":
                print(f"[跳过未确认] {b['title']} ({bid})")
                skipped += 1
                continue

            rm = remote_map.get(bid)
            if not args.all and rm and rm.get("updated_at") >= b.get("updated_at", ""):
                print(f"[已是最新] {b['title']} ({bid})")
                skipped += 1
                continue

            pkg = build_book_package_bytes(bid)
            print(f"[正在同步] {b['title']} ({bid}) -> {len(pkg) / (1024 * 1024):.2f} MB ...")
            up = client.post(
                f"{remote_url}/api/sync/upload-book",
                headers=headers,
                files={"file": (f"{bid}.zip", pkg, "application/zip")},
            )
            up.raise_for_status()
            print("  成功:", up.json())
            synced += 1

    print(f"\n同步结束：本次上传 {synced} 本，跳过 {skipped} 本。")


if __name__ == "__main__":
    main()
