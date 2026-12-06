"""Tests for selective question saving, legacy DB migration, review notebook, and export."""

from __future__ import annotations

import base64
import sqlite3
from io import BytesIO
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from app.bailian_client import BailianClient
from app.database import QuestionBankDB
from app.main import create_app


class FakeBailianClient(BailianClient):
    def __init__(self) -> None:
        super().__init__(max_concurrency=2)
        self.calls = 0

    async def _post_chat_completions(self, config, payload):
        self.calls += 1
        return {
            "model": payload["model"],
            "choices": [{"message": {"content": '{"answer": "cos(x)", "analysis": "正弦导数为余弦"}'}}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 15},
        }


def _png_data_url(color: tuple[int, int, int]) -> str:
    img = Image.new("RGB", (32, 32), color)
    buf = BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def test_legacy_db_auto_migration(tmp_path: Path):
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE questions (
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
        CREATE TABLE query_logs (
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
        INSERT INTO questions (
            cache_key, q_type, title, answer, created_at, updated_at
        ) VALUES ('legacy-key-1', 'single', '旧版题目', '旧答案', '2026-12-01', '2026-12-01');
        """
    )
    conn.close()

    db = QuestionBankDB(db_path=db_path)
    items = db.list_questions()["items"]
    assert len(items) == 1
    assert items[0]["is_saved"] is False
    assert items[0]["review_group"] == "默认复习本"
    assert items[0]["mastered"] is False


def test_save_from_log_batch_preserve_and_export(tmp_path: Path):
    fake = FakeBailianClient()
    app = create_app(
        config_path=tmp_path / "config.json",
        db_path=tmp_path / "bank.db",
        bailian_client=fake,
    )
    client = TestClient(app)

    # 1. Simulate an OCS image query
    img_url = _png_data_url((20, 120, 220))
    q_res = client.post(
        "/api/query",
        json={
            "type": "single",
            "title": "求导数 [图片1]",
            "options": "A. sin(x)\nB. cos(x)",
            "suggestion_title": "求导数 [图片1]",
            "images": [img_url],
        },
    )
    assert q_res.status_code == 200
    assert q_res.json()["code"] == 1

    logs = client.get("/api/logs").json()["items"]
    assert len(logs) == 1
    log_id = logs[0]["id"]
    assert logs[0]["is_saved"] is False

    # 2. Save straight from live monitor log into a custom review group with a note
    save_res = client.post(
        f"/api/logs/{log_id}/save",
        json={"review_group": "高等数学", "review_note": "sin导数是cos"},
    )
    assert save_res.status_code == 200
    saved_q = save_res.json()["item"]
    assert saved_q["is_saved"] is True
    assert saved_q["review_group"] == "高等数学"
    assert saved_q["review_note"] == "sin导数是cos"

    # 3. Repeat upsert on the same question MUST preserve user's review flags & notes
    re_upserted = app.state.db.upsert_question(
        q_type=saved_q["q_type"],
        title=saved_q["title"],
        options=saved_q["options"],
        answer=saved_q["answer"],
        analysis=saved_q["analysis"],
        image_hashes=saved_q["image_hashes"],
        image_thumbnails=saved_q["image_thumbnails"],
        cache_key=saved_q["cache_key"],
    )
    assert re_upserted["is_saved"] is True
    assert re_upserted["review_group"] == "高等数学"
    assert re_upserted["review_note"] == "sin导数是cos"

    # 4. Create two more manual questions and batch-save only one of them
    q2 = client.post(
        "/api/questions",
        json={"q_type": "judgement", "title": "1+1=2", "answer": "正确"},
    ).json()["item"]
    q3 = client.post(
        "/api/questions",
        json={"q_type": "completion", "title": "水的化学式是___", "answer": "H2O"},
    ).json()["item"]

    batch_res = client.post(
        "/api/questions/batch-save",
        json={"ids": [q2["id"]], "is_saved": True, "review_group": "基础常识"},
    )
    assert batch_res.status_code == 200
    assert batch_res.json()["updated"] == 1

    # Saved-only filter should return saved_q + q2 (not q3)
    saved_list = client.get("/api/questions?saved_only=true").json()
    assert saved_list["total"] == 2
    saved_ids = {it["id"] for it in saved_list["items"]}
    assert saved_ids == {saved_q["id"], q2["id"]}

    # Mark q2 mastered
    patch_res = client.patch(
        f"/api/questions/{q2['id']}/review",
        json={"mastered": True},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["item"]["mastered"] is True

    # Review groups summary
    groups = client.get("/api/review/groups").json()["groups"]
    group_map = {g["name"]: g for g in groups}
    assert group_map["高等数学"]["total"] == 1
    assert group_map["基础常识"]["mastered"] == 1

    # 5. Export selected question as printable HTML (with embedded thumbnail) & Markdown
    html_res = client.post(
        "/api/review/export",
        json={"ids": [saved_q["id"]], "format": "html", "title": "高数精选"},
    )
    assert html_res.status_code == 200
    assert "text/html" in html_res.headers["content-type"]
    html_body = html_res.text
    assert "高数精选" in html_body
    assert "sin导数是cos" in html_body
    assert "data:image/" in html_body

    md_res = client.post(
        "/api/review/export",
        json={"ids": [saved_q["id"], q2["id"]], "format": "markdown", "title": "复习笔记"},
    )
    assert md_res.status_code == 200
    assert "# 复习笔记" in md_res.text
    assert "cos(x)" in md_res.text
    assert "1+1=2" in md_res.text
