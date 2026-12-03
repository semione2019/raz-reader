from __future__ import annotations

import json
import shutil
from pathlib import Path
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from ..db import get_conn, rebuild_books_index
from ..middleware.quota import get_today_usage
from ..storage import book_dir, read_book_json

router = APIRouter(tags=["books"])


@router.get("/api/books")
def list_books():
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT b.*, COALESCE(p.last_page, 1) AS last_page, COALESCE(p.best_stars, 0.0) AS best_stars
            FROM books_index b
            LEFT JOIN progress p ON p.book_id = b.id AND p.profile_id = 'default'
            ORDER BY b.level ASC, b.title ASC
            """
        ).fetchall()
        attempt_rows = conn.execute(
            """
            SELECT book_id, overall_json
            FROM attempts
            WHERE profile_id = 'default' AND stale = 0
            """
        ).fetchall()

    scores_by_book: dict[str, list[float]] = {}
    for ar in attempt_rows:
        try:
            sc = float(json.loads(ar["overall_json"]).get("score", 0.0))
            scores_by_book.setdefault(ar["book_id"], []).append(sc)
        except Exception:
            pass

    items = []
    for r in rows:
        d = dict(r)
        if d["cover_thumb"]:
            d["coverThumbUrl"] = f"/api/books/{d['id']}/assets/{d['cover_thumb']}"
        else:
            d["coverThumbUrl"] = ""
        book_scores = scores_by_book.get(d["id"], [])
        d["avg_score"] = round(sum(book_scores) / len(book_scores), 1) if book_scores else None
        d["attempt_count"] = len(book_scores)
        items.append(d)
    return {"books": items}


@router.get("/api/books/{book_id}")
def get_book(book_id: str):
    try:
        book = read_book_json(book_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="绘本不存在")

    # Attach latest non-stale best attempt per sentence
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT sentence_id, overall_json, words_json, ai_tip, recording_path, created_at
            FROM attempts
            WHERE book_id = ? AND profile_id = 'default' AND stale = 0
            ORDER BY created_at DESC
            """,
            (book_id,),
        ).fetchall()

    best_by_sentence: dict[str, dict] = {}
    for r in rows:
        sid = r["sentence_id"]
        overall = json.loads(r["overall_json"])
        if sid not in best_by_sentence or overall.get("score", 0) > best_by_sentence[sid]["overall"].get("score", 0):
            best_by_sentence[sid] = {
                "overall": overall,
                "words": json.loads(r["words_json"]),
                "aiTip": r["ai_tip"],
                "createdAt": r["created_at"],
            }

    return {"book": book, "bestBySentence": best_by_sentence}


@router.get("/api/books/{book_id}/assets/{asset_path:path}")
def serve_book_asset(book_id: str, asset_path: str):
    bdir = book_dir(book_id).resolve()
    target = (bdir / asset_path).resolve()
    if bdir not in target.parents or not target.is_file():
        raise HTTPException(status_code=404, detail="资源不存在")
    return FileResponse(path=str(target))


@router.delete("/api/books/{book_id}")
def delete_book(book_id: str):
    bdir = book_dir(book_id)
    if bdir.exists():
        shutil.rmtree(bdir)
    rebuild_books_index()
    return {"ok": True}


@router.get("/api/stats/parent")
def parent_stats():
    usage = get_today_usage()
    with get_conn() as conn:
        recent = conn.execute(
            """
            SELECT id, book_id, page_number, sentence_id, provider, eval_mode, overall_json, words_json, ai_tip, stale, created_at
            FROM attempts
            WHERE profile_id = 'default'
            ORDER BY created_at DESC
            LIMIT 50
            """
        ).fetchall()

    attempts_list = []
    weak_counts: dict[str, int] = {}
    for r in recent:
        overall = json.loads(r["overall_json"])
        words = json.loads(r["words_json"])
        for w in words:
            if w.get("status") in ("mispronounced", "missing"):
                wk = w["word"].lower()
                weak_counts[wk] = weak_counts.get(wk, 0) + 1
        attempts_list.append(
            {
                "id": r["id"],
                "bookId": r["book_id"],
                "pageNumber": r["page_number"],
                "sentenceId": r["sentence_id"],
                "provider": r["provider"],
                "evalMode": r["eval_mode"],
                "overall": overall,
                "aiTip": r["ai_tip"],
                "stale": bool(r["stale"]),
                "createdAt": r["created_at"],
            }
        )

    top_weak = sorted(weak_counts.items(), key=lambda x: x[1], reverse=True)[:15]
    return {
        "usage": usage,
        "recentAttempts": attempts_list,
        "weakWords": [{"word": w, "count": c} for w, c in top_weak],
    }
