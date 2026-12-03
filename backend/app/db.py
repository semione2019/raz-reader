from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

from .config import settings
from .storage import ensure_data_dirs, read_book_json


def db_path() -> Path:
    return ensure_data_dirs() / "raz.sqlite"


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(str(db_path()), timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS books_index (
                id TEXT PRIMARY KEY,
                level TEXT NOT NULL,
                title TEXT NOT NULL,
                review_status TEXT NOT NULL DEFAULT 'pending',
                page_count INTEGER NOT NULL DEFAULT 0,
                content_page_count INTEGER NOT NULL DEFAULT 0,
                cover_thumb TEXT NOT NULL DEFAULT '',
                json_path TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS progress (
                profile_id TEXT NOT NULL DEFAULT 'default',
                book_id TEXT NOT NULL,
                last_page INTEGER NOT NULL DEFAULT 1,
                best_stars REAL NOT NULL DEFAULT 0.0,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (profile_id, book_id)
            );

            CREATE TABLE IF NOT EXISTS attempts (
                id TEXT PRIMARY KEY,
                profile_id TEXT NOT NULL DEFAULT 'default',
                book_id TEXT NOT NULL,
                page_number INTEGER NOT NULL,
                sentence_id TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                provider TEXT NOT NULL,
                eval_mode TEXT NOT NULL,
                overall_json TEXT NOT NULL,
                words_json TEXT NOT NULL,
                raw_json TEXT NOT NULL,
                recording_path TEXT NOT NULL DEFAULT '',
                ai_tip TEXT NOT NULL DEFAULT '',
                stale INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_attempts_sentence
                ON attempts (profile_id, sentence_id, stale, created_at DESC);

            CREATE TABLE IF NOT EXISTS word_gloss (
                lemma TEXT NOT NULL,
                sentence_id TEXT NOT NULL,
                pos TEXT NOT NULL DEFAULT '',
                zh_basic TEXT NOT NULL DEFAULT '',
                zh_context TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (lemma, sentence_id)
            );

            CREATE TABLE IF NOT EXISTS ecdict (
                word TEXT PRIMARY KEY,
                phonetic TEXT NOT NULL DEFAULT '',
                pos TEXT NOT NULL DEFAULT '',
                translation TEXT NOT NULL DEFAULT '',
                exchange TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS daily_usage (
                date TEXT PRIMARY KEY,
                eval_calls INTEGER NOT NULL DEFAULT 0,
                eval_billed_units INTEGER NOT NULL DEFAULT 0,
                llm_calls INTEGER NOT NULL DEFAULT 0,
                tts_chars INTEGER NOT NULL DEFAULT 0
            );
            """
        )
    seed_builtin_ecdict()
    rebuild_books_index()
    cleanup_old_recordings()


def seed_builtin_ecdict() -> None:
    """Seed minimal common RAZ vocabulary so offline dictionary works immediately even before full ECDICT import."""
    seed_words = [
        ("a", "ə", "art.", "一；一个", ""),
        ("an", "æn", "art.", "一；一个（用于元音前）", ""),
        ("and", "ænd", "conj.", "和；与", ""),
        ("apple", "'æpl", "n.", "苹果", "p:apples"),
        ("are", "ɑːr", "v.", "是（be的复数和现在时第二人称）", ""),
        ("banana", "bə'nɑːnə", "n.", "香蕉", "p:bananas"),
        ("big", "bɪɡ", "adj.", "大的", "r:bigger/t:biggest"),
        ("blue", "bluː", "adj./n.", "蓝色的；蓝色", ""),
        ("blueberry", "'bluːberi", "n.", "蓝莓", "p:blueberries"),
        ("body", "'bɒdi", "n.", "身体", "p:bodies"),
        ("broccoli", "'brɒkəli", "n.", "西兰花", ""),
        ("can", "kæn", "v./n.", "能；可以；罐头", ""),
        ("carrot", "'kærət", "n.", "胡萝卜", "p:carrots"),
        ("cob", "kɒb", "n.", "玉米芯；玉米棒", "p:cobs"),
        ("color", "'kʌlər", "n./v.", "颜色；涂色", "p:colors"),
        ("corn", "kɔːrn", "n.", "玉米", ""),
        ("course", "kɔːrs", "n.", "当然（of course）；过程", ""),
        ("did", "dɪd", "v.", "做（do的过去式）", "0:do"),
        ("different", "'dɪfrənt", "adj.", "不同的", ""),
        ("dog", "dɔːɡ", "n.", "狗", "p:dogs"),
        ("eat", "iːt", "v.", "吃", "p:eats/d:ate/3:eaten/i:eating"),
        ("eggplant", "'eɡplænt", "n.", "茄子", "p:eggplants"),
        ("energy", "'enərdʒi", "n.", "能量；精力", ""),
        ("eyes", "aɪz", "n.", "眼睛（复数）", "0:eye"),
        ("food", "fuːd", "n.", "食物", "p:foods"),
        ("fruit", "fruːt", "n.", "水果", "p:fruits"),
        ("grape", "ɡreɪp", "n.", "葡萄", "p:grapes"),
        ("green", "ɡriːn", "adj./n.", "绿色的；绿色", ""),
        ("grow", "ɡrəʊ", "v.", "生长；成长", "p:grows/d:grew/i:growing"),
        ("healthy", "'helθi", "adj.", "健康的", "r:healthier/t:healthiest"),
        ("heart", "hɑːrt", "n.", "心脏；心", "p:hearts"),
        ("help", "help", "v./n.", "帮助", "p:helps/d:helped/i:helping"),
        ("keep", "kiːp", "v.", "保持；保留", "p:keeps/d:kept/i:keeping"),
        ("know", "nəʊ", "v.", "知道；认识", "p:knows/d:knew/i:knowing"),
        ("lemon", "'lemən", "n.", "柠檬", "p:lemons"),
        ("make", "meɪk", "v.", "制作；使", "p:makes/d:made/i:making"),
        ("orange", "'ɔːrɪndʒ", "n./adj.", "橙子；橙色的", "p:oranges"),
        ("pepper", "'pepər", "n.", "甜椒；胡椒", "p:peppers"),
        ("potato", "pə'teɪtəʊ", "n.", "土豆；马铃薯", "p:potatoes"),
        ("purple", "'pɜːrpl", "adj./n.", "紫色的；紫色", ""),
        ("rainbow", "'reɪnbəʊ", "n.", "彩虹", "p:rainbows"),
        ("red", "red", "adj./n.", "红色的；红色", ""),
        ("sky", "skaɪ", "n.", "天空", "p:skies"),
        ("slice", "slaɪs", "n./v.", "薄片；切片", "p:slices"),
        ("snack", "snæk", "n.", "零食；小吃", "p:snacks"),
        ("some", "sʌm", "adj./pron.", "一些", ""),
        ("stomach", "'stʌmək", "n.", "胃；肚子", ""),
        ("strawberry", "'strɔːberi", "n.", "草莓", "p:strawberries"),
        ("strong", "strɒŋ", "adj.", "强壮的；强烈的", ""),
        ("sweet", "swiːt", "adj./n.", "甜的；糖果", ""),
        ("the", "ðə", "art.", "这；那", ""),
        ("this", "ðɪs", "pron./adj.", "这；这个", ""),
        ("tomato", "tə'meɪtəʊ", "n.", "西红柿", "p:tomatoes"),
        ("vegetable", "'vedʒtəbl", "n.", "蔬菜", "p:vegetables"),
        ("vitamins", "'vaɪtəmɪnz", "n.", "维生素（复数）", "0:vitamin"),
        ("yellow", "'jeləʊ", "adj./n.", "黄色的；黄色", ""),
        ("you", "juː", "pron.", "你；你们", ""),
        ("your", "jʊr", "pron.", "你的；你们的", ""),
    ]
    with get_conn() as conn:
        conn.executemany(
            """
            INSERT OR IGNORE INTO ecdict (word, phonetic, pos, translation, exchange)
            VALUES (?, ?, ?, ?, ?)
            """,
            seed_words,
        )


def index_book_from_json(book_id: str) -> None:
    data = read_book_json(book_id)
    pages = data.get("pages", [])
    content_pages = [p for p in pages if p.get("pageType") == "content"]
    cover_num = data.get("coverPageNumber", 1)
    cover_thumb = ""
    for p in pages:
        if p.get("pageNumber") == cover_num:
            img = p.get("image") or {}
            cover_thumb = img.get("thumb", "") if isinstance(img, dict) else str(img)
            break
    if not cover_thumb and pages:
        img = pages[0].get("image") or {}
        cover_thumb = img.get("thumb", "") if isinstance(img, dict) else str(img)

    json_file = str((ensure_data_dirs() / "books" / book_id / "book.json").resolve())
    now = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    review_status = (data.get("review") or {}).get("status", "pending")

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO books_index (
                id, level, title, review_status, page_count, content_page_count, cover_thumb, json_path, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                level=excluded.level,
                title=excluded.title,
                review_status=excluded.review_status,
                page_count=excluded.page_count,
                content_page_count=excluded.content_page_count,
                cover_thumb=excluded.cover_thumb,
                json_path=excluded.json_path,
                updated_at=excluded.updated_at
            """,
            (
                data["id"],
                data.get("level", "AA"),
                data.get("title", book_id),
                review_status,
                len(pages),
                len(content_pages),
                cover_thumb,
                json_file,
                now,
            ),
        )


def rebuild_books_index() -> int:
    books_root = ensure_data_dirs() / "books"
    count = 0
    found_ids: list[str] = []
    if books_root.exists():
        for entry in books_root.iterdir():
            if entry.is_dir() and (entry / "book.json").exists():
                index_book_from_json(entry.name)
                found_ids.append(entry.name)
                count += 1
    with get_conn() as conn:
        if found_ids:
            placeholders = ",".join("?" for _ in found_ids)
            conn.execute(f"DELETE FROM books_index WHERE id NOT IN ({placeholders})", found_ids)
        else:
            conn.execute("DELETE FROM books_index")
    return count


def cleanup_old_recordings() -> int:
    rec_root = ensure_data_dirs() / "recordings"
    if not rec_root.exists():
        return 0
    cutoff = datetime.now(timezone.utc) - timedelta(days=settings.recording_retention_days)
    removed = 0
    for f in rec_root.rglob("*.wav"):
        try:
            mtime = datetime.fromtimestamp(f.stat().st_mtime, tz=timezone.utc)
            if mtime < cutoff:
                f.unlink()
                removed += 1
        except OSError:
            pass
    return removed
