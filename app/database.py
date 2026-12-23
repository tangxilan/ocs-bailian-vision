"""SQLite question bank and query log persistence with image-aware cache keys and review support."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import AppConfig, DEFAULT_DATA_DIR
from .subject_classifier import evaluate_auto_save, resolve_question_subject

DEFAULT_REVIEW_GROUP = "默认复习本"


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
    """Thread-safe SQLite store for cached questions, review notebook, and live query logs."""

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
                    is_saved INTEGER NOT NULL DEFAULT 0,
                    review_group TEXT NOT NULL DEFAULT '默认复习本',
                    review_note TEXT NOT NULL DEFAULT '',
                    mastered INTEGER NOT NULL DEFAULT 0,
                    subject TEXT NOT NULL DEFAULT '',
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
                    completion_tokens INTEGER NOT NULL DEFAULT 0,
                    question_id INTEGER DEFAULT NULL,
                    subject TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_logs_id ON query_logs(id DESC);
                """
            )
            # Auto-migrate legacy databases created prior to v1.0.4 / v1.0.5
            q_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(questions)").fetchall()
            }
            migrations = [
                ("is_saved", "INTEGER NOT NULL DEFAULT 0"),
                ("review_group", "TEXT NOT NULL DEFAULT '默认复习本'"),
                ("review_note", "TEXT NOT NULL DEFAULT ''"),
                ("mastered", "INTEGER NOT NULL DEFAULT 0"),
                ("subject", "TEXT NOT NULL DEFAULT ''"),
            ]
            for col_name, col_def in migrations:
                if col_name not in q_cols:
                    conn.execute(f"ALTER TABLE questions ADD COLUMN {col_name} {col_def}")

            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_questions_saved ON questions(is_saved)"
            )

            l_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(query_logs)").fetchall()
            }
            if "question_id" not in l_cols:
                conn.execute(
                    "ALTER TABLE query_logs ADD COLUMN question_id INTEGER DEFAULT NULL"
                )
            if "subject" not in l_cols:
                conn.execute(
                    "ALTER TABLE query_logs ADD COLUMN subject TEXT NOT NULL DEFAULT ''"
                )
            conn.commit()

    @staticmethod
    def _row_to_question(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        for col in ("image_hashes", "image_thumbnails"):
            try:
                d[col] = json.loads(d.get(col) or "[]")
            except Exception:
                d[col] = []
        d["has_images"] = bool(d.get("has_images"))
        d["is_saved"] = bool(d.get("is_saved"))
        d["mastered"] = bool(d.get("mastered"))
        d["review_group"] = str(d.get("review_group") or DEFAULT_REVIEW_GROUP)
        d["review_note"] = str(d.get("review_note") or "")
        d["subject"] = str(d.get("subject") or "")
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
        if "is_saved" in d:
            d["is_saved"] = bool(d.get("is_saved"))
        d["subject"] = str(d.get("subject") or "")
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
        is_saved: bool | None = None,
        review_group: str | None = None,
        review_note: str | None = None,
        mastered: bool | None = None,
        subject: str | None = None,
    ) -> dict[str, Any]:
        hashes = list(image_hashes or [])
        thumbs = list(image_thumbnails or [])
        key = cache_key or compute_cache_key(q_type, title, options, hashes)
        now = _now_iso()
        has_images = 1 if (hashes or thumbs) else 0
        image_count = max(len(hashes), len(thumbs))

        saved_insert = 1 if is_saved else 0
        group_insert = (review_group or DEFAULT_REVIEW_GROUP).strip() or DEFAULT_REVIEW_GROUP
        note_insert = review_note or ""
        mastered_insert = 1 if mastered else 0
        subject_insert = (subject or "").strip()

        saved_upd = (1 if is_saved else 0) if is_saved is not None else None
        group_upd = (review_group.strip() or DEFAULT_REVIEW_GROUP) if review_group is not None else None
        note_upd = review_note if review_note is not None else None
        mastered_upd = (1 if mastered else 0) if mastered is not None else None
        subject_upd = subject.strip() if (subject is not None and subject.strip()) else None

        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO questions (
                    cache_key, q_type, title, raw_title, options, answer, analysis,
                    has_images, image_count, image_hashes, image_thumbnails,
                    model, source, hit_count,
                    is_saved, review_group, review_note, mastered, subject,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?)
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
                    is_saved = COALESCE(?, questions.is_saved),
                    review_group = COALESCE(?, questions.review_group),
                    review_note = COALESCE(?, questions.review_note),
                    mastered = COALESCE(?, questions.mastered),
                    subject = COALESCE(?, questions.subject),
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
                    saved_insert,
                    group_insert,
                    note_insert,
                    mastered_insert,
                    subject_insert,
                    now,
                    now,
                    saved_upd,
                    group_upd,
                    note_upd,
                    mastered_upd,
                    subject_upd,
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
        review_group: str = "",
        saved_only: bool = False,
    ) -> dict[str, Any]:
        where: list[str] = []
        params: list[Any] = []
        if search.strip():
            like = f"%{search.strip()}%"
            where.append(
                "(title LIKE ? OR options LIKE ? OR answer LIKE ? OR review_note LIKE ?)"
            )
            params.extend([like, like, like, like])
        if saved_only:
            where.append("is_saved = 1")
        if review_group.strip():
            where.append("review_group = ?")
            params.append(review_group.strip())

        if filter_type == "image":
            where.append("has_images = 1")
        elif filter_type == "text":
            where.append("has_images = 0")
        elif filter_type == "saved":
            where.append("is_saved = 1")
        elif filter_type == "unmastered":
            where.append("mastered = 0")
        elif filter_type == "mastered":
            where.append("mastered = 1")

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

    def list_review_groups(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT review_group,
                       COUNT(*) AS total,
                       SUM(CASE WHEN mastered = 1 THEN 1 ELSE 0 END) AS mastered_count
                FROM questions
                WHERE is_saved = 1
                GROUP BY review_group
                ORDER BY total DESC, review_group ASC
                """
            ).fetchall()
            return [
                {
                    "name": row["review_group"],
                    "total": int(row["total"]),
                    "mastered": int(row["mastered_count"] or 0),
                }
                for row in rows
            ]

    def set_saved_status(
        self,
        q_ids: list[int],
        is_saved: bool,
        review_group: str | None = None,
    ) -> int:
        ids = [int(i) for i in q_ids if int(i) > 0]
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        now = _now_iso()
        saved_int = 1 if is_saved else 0
        with self._lock, self._connect() as conn:
            if review_group is not None and review_group.strip():
                cur = conn.execute(
                    f"UPDATE questions SET is_saved = ?, review_group = ?, updated_at = ? WHERE id IN ({placeholders})",
                    [saved_int, review_group.strip(), now, *ids],
                )
            else:
                cur = conn.execute(
                    f"UPDATE questions SET is_saved = ?, updated_at = ? WHERE id IN ({placeholders})",
                    [saved_int, now, *ids],
                )
            conn.commit()
            return cur.rowcount

    def set_mastered(self, q_id: int, mastered: bool) -> dict[str, Any] | None:
        return self.update_question(q_id, mastered=mastered)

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
        is_saved: bool | None = None,
        review_group: str | None = None,
        review_note: str | None = None,
        mastered: bool | None = None,
        subject: str | None = None,
        model: str | None = None,
        source: str | None = None,
    ) -> dict[str, Any] | None:
        existing = self.get_question(q_id)
        if not existing:
            return None
        new_type = q_type if q_type is not None else existing["q_type"]
        new_title = title if title is not None else existing["title"]
        new_options = options if options is not None else existing["options"]
        new_answer = answer if answer is not None else existing["answer"]
        new_analysis = analysis if analysis is not None else existing["analysis"]
        new_saved = (1 if is_saved else 0) if is_saved is not None else (1 if existing["is_saved"] else 0)
        new_group = (
            (review_group.strip() or DEFAULT_REVIEW_GROUP)
            if review_group is not None
            else existing["review_group"]
        )
        new_note = review_note if review_note is not None else existing["review_note"]
        new_mastered = (1 if mastered else 0) if mastered is not None else (1 if existing["mastered"] else 0)
        new_subject = subject.strip() if subject is not None else existing.get("subject", "")
        new_model = model if model is not None else existing.get("model", "")
        new_key = compute_cache_key(
            new_type, new_title, new_options, existing.get("image_hashes", [])
        )
        content_changed = any(
            x is not None for x in (q_type, title, options, answer, analysis)
        )
        subject_changed = subject is not None and subject.strip() != (existing.get("subject") or "")
        if source is not None:
            new_source = source
        else:
            new_source = "manual" if (content_changed or subject_changed) else existing.get("source", "bailian")
        now = _now_iso()

        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE questions
                SET cache_key = ?, q_type = ?, title = ?, options = ?, answer = ?, analysis = ?,
                    is_saved = ?, review_group = ?, review_note = ?, mastered = ?, subject = ?,
                    model = ?, source = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    new_key,
                    new_type,
                    new_title,
                    new_options,
                    new_answer,
                    new_analysis,
                    new_saved,
                    new_group,
                    new_note,
                    new_mastered,
                    new_subject,
                    new_model,
                    new_source,
                    now,
                    q_id,
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM questions WHERE id = ?", (q_id,)).fetchone()
            return self._row_to_question(row) if row else None

    def delete_question(self, q_id: int) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM questions WHERE id = ?", (q_id,))
            conn.commit()
            return cur.rowcount > 0

    def delete_questions_batch(self, q_ids: list[int]) -> int:
        ids = [int(i) for i in q_ids if int(i) > 0]
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                f"DELETE FROM questions WHERE id IN ({placeholders})", ids
            )
            conn.commit()
            return cur.rowcount

    def clear_questions(self) -> int:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM questions")
            conn.commit()
            return cur.rowcount

    def get_questions_for_export(
        self,
        q_ids: list[int] | None = None,
        saved_only: bool = False,
        review_group: str = "",
    ) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if q_ids:
                ids = [int(i) for i in q_ids if int(i) > 0]
                if not ids:
                    return []
                placeholders = ",".join("?" for _ in ids)
                rows = conn.execute(
                    f"SELECT * FROM questions WHERE id IN ({placeholders}) ORDER BY updated_at DESC, id DESC",
                    ids,
                ).fetchall()
                return [self._row_to_question(r) for r in rows]

            where: list[str] = []
            params: list[Any] = []
            if saved_only:
                where.append("is_saved = 1")
            if review_group.strip():
                where.append("review_group = ?")
                params.append(review_group.strip())
            where_sql = f"WHERE {' AND '.join(where)}" if where else ""
            rows = conn.execute(
                f"SELECT * FROM questions {where_sql} ORDER BY updated_at DESC, id DESC",
                params,
            ).fetchall()
            return [self._row_to_question(r) for r in rows]

    def list_question_subjects(self) -> list[str]:
        """Return distinct, non-empty subjects currently represented in the question bank."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT TRIM(subject) AS subject
                FROM questions
                WHERE subject IS NOT NULL AND TRIM(subject) != ''
                ORDER BY subject COLLATE NOCASE ASC
                """
            ).fetchall()
            return [str(row["subject"]) for row in rows]

    def export_questions(self) -> list[dict[str, Any]]:
        return self.get_questions_for_export()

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
                is_saved=bool(item["is_saved"]) if "is_saved" in item else None,
                review_group=str(item["review_group"]) if item.get("review_group") else None,
                review_note=str(item["review_note"]) if "review_note" in item else None,
                mastered=bool(item["mastered"]) if "mastered" in item else None,
            )
            count += 1
        return count

    def save_from_log(
        self,
        log_id: int,
        review_group: str = DEFAULT_REVIEW_GROUP,
        review_note: str = "",
    ) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            log_row = conn.execute(
                "SELECT * FROM query_logs WHERE id = ?", (log_id,)
            ).fetchone()
            if not log_row:
                return None
            log = self._row_to_log(log_row)
            q_id = log.get("question_id")
            if q_id:
                existing = self.get_question(int(q_id))
                if existing:
                    return self.update_question(
                        int(q_id),
                        is_saved=True,
                        review_group=review_group.strip() or existing["review_group"],
                        review_note=review_note if review_note else existing["review_note"],
                    )

            title = str(log.get("title") or "").strip()
            answer = str(log.get("answer") or "").strip()
            if not title or not answer:
                return None

            thumbs = list(log.get("image_thumbnails") or [])
            saved = self.upsert_question(
                q_type=str(log.get("q_type") or "unknown"),
                title=title,
                raw_title=title,
                options=str(log.get("options") or ""),
                answer=answer,
                analysis=str(log.get("analysis") or ""),
                image_thumbnails=thumbs,
                model=str(log.get("model") or "bailian"),
                source="bailian",
                is_saved=True,
                review_group=review_group.strip() or DEFAULT_REVIEW_GROUP,
                review_note=review_note,
            )
            conn.execute(
                "UPDATE query_logs SET question_id = ? WHERE id = ?",
                (saved["id"], log_id),
            )
            conn.commit()
            return saved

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
        question_id: int | None = None,
        subject: str = "",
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
                    prompt_tokens, completion_tokens, question_id, subject
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    question_id,
                    (subject or "").strip(),
                ),
            )
            conn.commit()
            row = conn.execute(
                """
                SELECT l.*, COALESCE(q.is_saved, 0) AS is_saved
                FROM query_logs l
                LEFT JOIN questions q ON l.question_id = q.id
                WHERE l.id = ?
                """,
                (cur.lastrowid,),
            ).fetchone()
            return self._row_to_log(row)

    def get_log(self, log_id: int) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT l.*, COALESCE(q.is_saved, 0) AS is_saved
                FROM query_logs l
                LEFT JOIN questions q ON l.question_id = q.id
                WHERE l.id = ?
                """,
                (log_id,),
            ).fetchone()
            return self._row_to_log(row) if row else None

    def list_logs(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT l.*, COALESCE(q.is_saved, 0) AS is_saved
                FROM query_logs l
                LEFT JOIN questions q ON l.question_id = q.id
                ORDER BY l.id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [self._row_to_log(r) for r in rows]

    def clear_logs(self) -> int:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM query_logs")
            conn.commit()
            return cur.rowcount

    def auto_save_existing_by_subjects(self, config: AppConfig) -> int:
        """Scan unsaved questions, infer subject if missing, and auto-save checked subjects."""
        if not config.auto_save_enabled:
            return 0
        saved_count = 0
        now = _now_iso()
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, title, options, subject FROM questions WHERE is_saved = 0"
            ).fetchall()
            for row in rows:
                subj = resolve_question_subject(
                    row["subject"] or "",
                    row["title"] or "",
                    row["options"] or "",
                    config.custom_subjects,
                )
                should_save, target_group = evaluate_auto_save(subj, config)
                if should_save:
                    conn.execute(
                        "UPDATE questions SET is_saved = 1, review_group = ?, subject = ?, updated_at = ? WHERE id = ?",
                        (target_group, subj, now, row["id"]),
                    )
                    saved_count += 1
                elif subj and not row["subject"]:
                    conn.execute(
                        "UPDATE questions SET subject = ? WHERE id = ?",
                        (subj, row["id"]),
                    )
            conn.commit()
        return saved_count

    def get_stats(self) -> dict[str, Any]:
        today = f"{_today_prefix()}%"
        with self._lock, self._connect() as conn:
            total_questions = conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0]
            saved_questions = conn.execute(
                "SELECT COUNT(*) FROM questions WHERE is_saved = 1"
            ).fetchone()[0]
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
                "saved_questions": int(saved_questions),
                "image_questions": int(image_questions),
                "total_queries": int(total_queries),
                "today_queries": int(today_queries),
                "image_queries": int(image_queries),
                "cache_hits": int(cache_hits),
                "cache_hit_rate": hit_rate,
                "total_tokens": total_tokens,
            }
