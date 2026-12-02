"""SQLite question bank and query log persistence with image-aware cache keys."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import DEFAULT_DATA_DIR


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _today_prefix() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")


def _norm_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip()).lower()


def compute_cache_key(
    q_type: str, title: str, options: str, image_hashes: list[str]
) -> str:
    """Compute a collision-free cache key combining type, text, options, and ordered image hashes."""
    payload = json.dumps(
        {
            "t": (q_type or "unknown").strip().lower(),
            "q": _norm_text(title),
            "o": _norm_text(options),
            "imgs": list(image_hashes),
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class QuestionBankDB:
    """Thread-safe SQLite store for cached questions and live query logs."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or (DEFAULT_DATA_DIR / "bank.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS questions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    cache_key TEXT NOT NULL UNIQUE,
                    q_type TEXT NOT NULL DEFAULT 'unknown',
                    title TEXT NOT NULL,
                    raw_title TEXT NOT NULL DEFAULT '',
                    options TEXT NOT NULL DEFAULT '',
                    answer TEXT NOT NULL,
                    analysis TEXT NOT NULL DEFAULT '',
                    has_images INTEGER NOT NULL DEFAULT 0,
                    image_count INTEGER NOT NULL DEFAULT 0,
                    image_hashes TEXT NOT NULL DEFAULT '[]',
                    image_thumbnails TEXT NOT NULL DEFAULT '[]',
                    model TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT 'bailian',
                    hit_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_questions_updated ON questions(updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_questions_has_images ON questions(has_images);

                CREATE TABLE IF NOT EXISTS query_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    q_type TEXT NOT NULL DEFAULT 'unknown',
                    title TEXT NOT NULL,
                    options TEXT NOT NULL DEFAULT '',
                    answer TEXT NOT NULL DEFAULT '',
                    analysis TEXT NOT NULL DEFAULT '',
                    has_images INTEGER NOT NULL DEFAULT 0,
                    image_count INTEGER NOT NULL DEFAULT 0,
                    image_thumbnails TEXT NOT NULL DEFAULT '[]',
                    model TEXT NOT NULL DEFAULT '',
                    cache_hit INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'success',
                    error_msg TEXT NOT NULL DEFAULT '',
                    latency_ms INTEGER NOT NULL DEFAULT 0,
                    prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    completion_tokens INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_logs_id ON query_logs(id DESC);
                """
            )

    @staticmethod
    def _row_to_question(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        for col in ("image_hashes", "image_thumbnails"):
            try:
                d[col] = json.loads(d.get(col) or "[]")
            except Exception:
                d[col] = []
        d["has_images"] = bool(d.get("has_images"))
        return d

    @staticmethod
    def _row_to_log(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            d["image_thumbnails"] = json.loads(d.get("image_thumbnails") or "[]")
        except Exception:
            d["image_thumbnails"] = []
        d["has_images"] = bool(d.get("has_images"))
        d["cache_hit"] = bool(d.get("cache_hit"))
        return d

    def find_cached(self, cache_key: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM questions WHERE cache_key = ?", (cache_key,)
            ).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE questions SET hit_count = hit_count + 1 WHERE id = ?",
                (row["id"],),
            )
            conn.commit()
            d = self._row_to_question(row)
            d["hit_count"] = int(d.get("hit_count", 0)) + 1
            return d

    def upsert_question(
        self,
        *,
        q_type: str,
        title: str,
        raw_title: str = "",
        options: str = "",
        answer: str,
        analysis: str = "",
        image_hashes: list[str] | None = None,
        image_thumbnails: list[str] | None = None,
        model: str = "",
        source: str = "bailian",
        cache_key: str | None = None,
    ) -> dict[str, Any]:
        hashes = list(image_hashes or [])
        thumbs = list(image_thumbnails or [])
        key = cache_key or compute_cache_key(q_type, title, options, hashes)
        now = _now_iso()
        has_images = 1 if (hashes or thumbs) else 0
        image_count = max(len(hashes), len(thumbs))

        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO questions (
                    cache_key, q_type, title, raw_title, options, answer, analysis,
                    has_images, image_count, image_hashes, image_thumbnails,
                    model, source, hit_count, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    q_type = excluded.q_type,
                    title = excluded.title,
                    raw_title = CASE WHEN excluded.raw_title != '' THEN excluded.raw_title ELSE questions.raw_title END,
                    options = excluded.options,
                    answer = excluded.answer,
                    analysis = excluded.analysis,
                    has_images = excluded.has_images,
                    image_count = excluded.image_count,
                    image_hashes = excluded.image_hashes,
                    image_thumbnails = CASE WHEN excluded.image_thumbnails != '[]' THEN excluded.image_thumbnails ELSE questions.image_thumbnails END,
                    model = excluded.model,
                    source = excluded.source,
                    updated_at = excluded.updated_at
                """,
                (
                    key,
                    q_type,
                    title,
                    raw_title or title,
                    options,
                    answer,
                    analysis,
                    has_images,
                    image_count,
                    json.dumps(hashes, ensure_ascii=False),
                    json.dumps(thumbs, ensure_ascii=False),
                    model,
                    source,
                    now,
                    now,
                ),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM questions WHERE cache_key = ?", (key,)
            ).fetchone()
            return self._row_to_question(row)

    def list_questions(
        self,
        search: str = "",
        filter_type: str = "all",
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        where: list[str] = []
        params: list[Any] = []
        if search.strip():
            like = f"%{search.strip()}%"
            where.append("(title LIKE ? OR options LIKE ? OR answer LIKE ?)")
            params.extend([like, like, like])
        if filter_type == "image":
            where.append("has_images = 1")
        elif filter_type == "text":
            where.append("has_images = 0")

        where_sql = f"WHERE {' AND '.join(where)}" if where else ""
        offset = max(0, (page - 1) * page_size)

        with self._lock, self._connect() as conn:
            total = conn.execute(
                f"SELECT COUNT(*) FROM questions {where_sql}", params
            ).fetchone()[0]
            rows = conn.execute(
                f"SELECT * FROM questions {where_sql} ORDER BY updated_at DESC, id DESC LIMIT ? OFFSET ?",
                [*params, page_size, offset],
            ).fetchall()
            return {
                "items": [self._row_to_question(r) for r in rows],
                "total": int(total),
                "page": page,
                "page_size": page_size,
            }

    def get_question(self, q_id: int) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM questions WHERE id = ?", (q_id,)).fetchone()
            return self._row_to_question(row) if row else None

    def update_question(
        self,
        q_id: int,
        *,
        q_type: str | None = None,
        title: str | None = None,
        options: str | None = None,
        answer: str | None = None,
        analysis: str | None = None,
    ) -> dict[str, Any] | None:
        existing = self.get_question(q_id)
        if not existing:
            return None
        new_type = q_type if q_type is not None else existing["q_type"]
        new_title = title if title is not None else existing["title"]
        new_options = options if options is not None else existing["options"]
        new_answer = answer if answer is not None else existing["answer"]
        new_analysis = analysis if analysis is not None else existing["analysis"]
        new_key = compute_cache_key(
            new_type, new_title, new_options, existing.get("image_hashes", [])
        )
        now = _now_iso()

        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE questions
                SET cache_key = ?, q_type = ?, title = ?, options = ?, answer = ?, analysis = ?,
                    source = 'manual', updated_at = ?
                WHERE id = ?
                """,
                (new_key, new_type, new_title, new_options, new_answer, new_analysis, now, q_id),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM questions WHERE id = ?", (q_id,)).fetchone()
            return self._row_to_question(row) if row else None

    def delete_question(self, q_id: int) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM questions WHERE id = ?", (q_id,))
            conn.commit()
            return cur.rowcount > 0

    def clear_questions(self) -> int:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM questions")
            conn.commit()
            return cur.rowcount

    def export_questions(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM questions ORDER BY id DESC").fetchall()
            return [self._row_to_question(r) for r in rows]

    def import_questions(self, items: list[dict[str, Any]]) -> int:
        count = 0
        for item in items:
            title = str(item.get("title") or "").strip()
            answer = str(item.get("answer") or "").strip()
            if not title or not answer:
                continue
            self.upsert_question(
                q_type=str(item.get("q_type") or item.get("type") or "unknown"),
                title=title,
                raw_title=str(item.get("raw_title") or title),
                options=str(item.get("options") or ""),
                answer=answer,
                analysis=str(item.get("analysis") or ""),
                image_hashes=list(item.get("image_hashes") or []),
                image_thumbnails=list(item.get("image_thumbnails") or []),
                model=str(item.get("model") or "import"),
                source=str(item.get("source") or "import"),
            )
            count += 1
        return count

    def add_log(
        self,
        *,
        q_type: str,
        title: str,
        options: str,
        answer: str,
        analysis: str,
        image_thumbnails: list[str],
        model: str,
        cache_hit: bool,
        status: str,
        error_msg: str = "",
        latency_ms: int = 0,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
    ) -> dict[str, Any]:
        now = _now_iso()
        has_images = 1 if image_thumbnails else 0
        image_count = len(image_thumbnails)
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO query_logs (
                    created_at, q_type, title, options, answer, analysis,
                    has_images, image_count, image_thumbnails,
                    model, cache_hit, status, error_msg, latency_ms,
                    prompt_tokens, completion_tokens
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now,
                    q_type,
                    title,
                    options,
                    answer,
                    analysis,
                    has_images,
                    image_count,
                    json.dumps(image_thumbnails, ensure_ascii=False),
                    model,
                    1 if cache_hit else 0,
                    status,
                    error_msg,
                    latency_ms,
                    prompt_tokens,
                    completion_tokens,
                ),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM query_logs WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
            return self._row_to_log(row)

    def list_logs(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM query_logs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [self._row_to_log(r) for r in rows]

    def clear_logs(self) -> int:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM query_logs")
            conn.commit()
            return cur.rowcount

    def get_stats(self) -> dict[str, Any]:
        today = f"{_today_prefix()}%"
        with self._lock, self._connect() as conn:
            total_questions = conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0]
            image_questions = conn.execute(
                "SELECT COUNT(*) FROM questions WHERE has_images = 1"
            ).fetchone()[0]
            total_queries = conn.execute("SELECT COUNT(*) FROM query_logs").fetchone()[0]
            today_queries = conn.execute(
                "SELECT COUNT(*) FROM query_logs WHERE created_at LIKE ?", (today,)
            ).fetchone()[0]
            image_queries = conn.execute(
                "SELECT COUNT(*) FROM query_logs WHERE has_images = 1"
            ).fetchone()[0]
            cache_hits = conn.execute(
                "SELECT COUNT(*) FROM query_logs WHERE cache_hit = 1"
            ).fetchone()[0]
            token_row = conn.execute(
                "SELECT COALESCE(SUM(prompt_tokens + completion_tokens), 0) FROM query_logs"
            ).fetchone()
            total_tokens = int(token_row[0] or 0)
            hit_rate = round((cache_hits / total_queries) * 100, 1) if total_queries else 0.0
            return {
                "total_questions": int(total_questions),
                "image_questions": int(image_questions),
                "total_queries": int(total_queries),
                "today_queries": int(today_queries),
                "image_queries": int(image_queries),
                "cache_hits": int(cache_hits),
                "cache_hit_rate": hit_rate,
                "total_tokens": total_tokens,
            }
