from __future__ import annotations

import csv
import io
import sqlite3
from pathlib import Path
import httpx

from app.db import db_path, init_db
from app.storage import ensure_data_dirs

ECDICT_URL = "https://raw.githubusercontent.com/skywind3000/ECDICT/master/ecdict.csv"


def download_and_import() -> None:
    init_db()
    cache_csv = ensure_data_dirs() / "ecdict.csv"
    if not cache_csv.exists() or cache_csv.stat().st_size < 10_000_000:
        print(f"Downloading full ECDICT from {ECDICT_URL} ...")
        with httpx.stream("GET", ECDICT_URL, follow_redirects=True, timeout=60.0) as r:
            r.raise_for_status()
            tmp = cache_csv.with_suffix(".csv.tmp")
            with tmp.open("wb") as f:
                for chunk in r.iter_bytes(chunk_size=65536):
                    f.write(chunk)
            tmp.replace(cache_csv)
    print(f"ECDICT CSV ready: {cache_csv} ({cache_csv.stat().st_size} bytes)")

    conn = sqlite3.connect(str(db_path()), timeout=30.0)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")

    batch: list[tuple[str, str, str, str, str]] = []
    inserted = 0
    with cache_csv.open("r", encoding="utf-8", errors="ignore", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            word = (row.get("word") or "").strip().lower()
            if not word:
                continue
            phonetic = (row.get("phonetic") or "").strip()
            pos = (row.get("pos") or "").strip()
            trans = (row.get("translation") or "").strip().replace("\\n", "；")
            exchange = (row.get("exchange") or "").strip()
            if not trans and not phonetic:
                continue
            batch.append((word, phonetic, pos, trans, exchange))
            if len(batch) >= 20000:
                conn.executemany(
                    """
                    INSERT INTO ecdict (word, phonetic, pos, translation, exchange)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(word) DO UPDATE SET
                        phonetic=CASE WHEN excluded.phonetic != '' THEN excluded.phonetic ELSE ecdict.phonetic END,
                        pos=CASE WHEN excluded.pos != '' THEN excluded.pos ELSE ecdict.pos END,
                        translation=CASE WHEN excluded.translation != '' THEN excluded.translation ELSE ecdict.translation END,
                        exchange=CASE WHEN excluded.exchange != '' THEN excluded.exchange ELSE ecdict.exchange END
                    """,
                    batch,
                )
                inserted += len(batch)
                batch.clear()
        if batch:
            conn.executemany(
                """
                INSERT INTO ecdict (word, phonetic, pos, translation, exchange)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(word) DO UPDATE SET
                    phonetic=CASE WHEN excluded.phonetic != '' THEN excluded.phonetic ELSE ecdict.phonetic END,
                    pos=CASE WHEN excluded.pos != '' THEN excluded.pos ELSE ecdict.pos END,
                    translation=CASE WHEN excluded.translation != '' THEN excluded.translation ELSE ecdict.translation END,
                    exchange=CASE WHEN excluded.exchange != '' THEN excluded.exchange ELSE ecdict.exchange END
                """,
                batch,
            )
            inserted += len(batch)

    conn.commit()
    total = conn.execute("SELECT COUNT(*) FROM ecdict").fetchone()[0]
    conn.close()
    print(f"Imported {inserted} rows; total rows in ecdict table: {total}")


if __name__ == "__main__":
    download_and_import()
