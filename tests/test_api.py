"""End-to-end API tests simulating OCS 5.0 imageOptimize requests."""

from __future__ import annotations

import base64
from io import BytesIO
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image

from app.bailian_client import BailianClient, BailianResponse
from app.main import create_app


def _png_data_url(color: tuple[int, int, int]) -> str:
    img = Image.new("RGB", (40, 40), color)
    buf = BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


class FakeBailianClient(BailianClient):
    """Deterministic fake Bailian client recording payloads sent to the model."""

    def __init__(self) -> None:
        super().__init__(max_concurrency=2)
        self.calls: list[dict[str, Any]] = []
        self.next_raw_reply: str = '{"answer": "[图片2]", "analysis": "图2符合题意"}'

    async def _post_chat_completions(self, config, payload):
        self.calls.append(payload)
        return {
            "model": payload["model"],
            "choices": [{"message": {"content": self.next_raw_reply}}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 25},
        }

    async def _fetch_models_json(self, config, url: str):
        return {
            "data": [
                {"id": "deepseek-v3", "owned_by": "deepseek"},
                {"id": "qwen3.8-flash", "owned_by": "aliyun"},
                {"id": "qwen4-max", "owned_by": "aliyun"},
                {"id": "qwen3.7-plus", "owned_by": "aliyun"},
                {"id": "qwen3-vl-plus", "owned_by": "aliyun"},
            ]
        }


def _make_test_client(tmp_path: Path):
    fake = FakeBailianClient()
    app = create_app(
        config_path=tmp_path / "config.json",
        db_path=tmp_path / "bank.db",
        bailian_client=fake,
    )
    return TestClient(app), fake


def test_ocs_config_satisfies_image_optimize_rules(tmp_path: Path):
    client, _ = _make_test_client(tmp_path)
    res = client.get("/api/ocs-config")
    assert res.status_code == 200
    wrappers = res.json()["wrappers"]
    assert isinstance(wrappers, list) and len(wrappers) == 1
    w = wrappers[0]

    # Mirrors OCS AnswerWrapperParser.fromObject + isAnswererWrapperSupportImageOptimize
    assert w["method"].lower() == "post"
    assert w["type"] == "GM_xmlhttpRequest"
    assert "${suggestion_title}" in str(w["data"]["suggestion_title"])
    assert "${suggestion_options}" in str(w["data"]["suggestion_options"])
    assert "images" in w["data"]["images"]["handler"]
    assert isinstance(w["handler"], str) and "res.answer" in w["handler"]


def test_ocs_image_query_and_image_aware_cache(tmp_path: Path):
    client, fake = _make_test_client(tmp_path)

    img_q = _png_data_url((255, 0, 0))
    img_opt_a = _png_data_url((0, 255, 0))
    img_opt_b = _png_data_url((0, 0, 255))

    payload1 = {
        "type": "single",
        "title": "下图中哪个代表正弦曲线？ https://example.com/q.png",
        "options": "A. https://example.com/a.png\nB. https://example.com/b.png",
        "suggestion_title": "下图中哪个代表正弦曲线？ [图片1] ",
        "suggestion_options": "A.  [图片2] \nB.  [图片3] ",
        "images": [img_q, img_opt_a, img_opt_b],
    }

    # First call -> hits FakeBailianClient with 3 interleaved images
    r1 = client.post("/api/query", json=payload1)
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["code"] == 1
    assert d1["answer"] == "[图片2]"
    assert d1["cache_hit"] is False
    assert d1["image_count"] == 3
    assert len(fake.calls) == 1

    sent_content = fake.calls[0]["messages"][1]["content"]
    image_blocks = [b for b in sent_content if isinstance(b, dict) and b.get("type") == "image_url"]
    assert len(image_blocks) == 3

    # Second identical call -> must hit SQLite cache (no extra Bailian call)
    r2 = client.post("/api/query", json=payload1)
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["code"] == 1
    assert d2["cache_hit"] is True
    assert d2["answer"] == "[图片2]"
    assert len(fake.calls) == 1

    # Third call: SAME text stem, DIFFERENT image bytes -> MUST miss cache and call model again!
    fake.next_raw_reply = '{"answer": "[图片3]", "analysis": "换图后选图3"}'
    payload_diff_img = dict(payload1)
    payload_diff_img["images"] = [_png_data_url((255, 255, 0)), img_opt_a, img_opt_b]
    r3 = client.post("/api/query", json=payload_diff_img)
    assert r3.status_code == 200
    d3 = r3.json()
    assert d3["code"] == 1
    assert d3["cache_hit"] is False
    assert d3["answer"] == "[图片3]"
    assert len(fake.calls) == 2


def test_questions_crud_and_config_masking(tmp_path: Path):
    client, _ = _make_test_client(tmp_path)

    # Set API key and verify masking on GET
    put_res = client.put(
        "/api/config",
        json={"bailian_api_key": "sk-1234567890abcdef", "vision_model": "qwen-vl-max"},
    )
    assert put_res.status_code == 200
    pub_cfg = client.get("/api/config").json()
    assert pub_cfg["has_bailian_api_key"] is True
    assert pub_cfg["bailian_api_key"] == "sk-****cdef"

    # Updating unrelated field with masked key must NOT overwrite real key
    client.put("/api/config", json={"bailian_api_key": "sk-****cdef", "temperature": 0.2})
    assert client.app.state.cfg_mgr.get().bailian_api_key == "sk-1234567890abcdef"

    # Question CRUD
    c_res = client.post(
        "/api/questions",
        json={
            "q_type": "single",
            "title": "1+1等于几？",
            "options": "A. 1\nB. 2",
            "answer": "2",
            "analysis": "基础加法",
        },
    )
    assert c_res.status_code == 200
    q_id = c_res.json()["item"]["id"]

    list_res = client.get("/api/questions?search=等于几").json()
    assert list_res["total"] == 1

    u_res = client.put(f"/api/questions/{q_id}", json={"answer": "2"})
    assert u_res.status_code == 200

    del_res = client.delete(f"/api/questions/{q_id}")
    assert del_res.status_code == 200
    assert client.get("/api/questions").json()["total"] == 0


def test_resolve_default_data_dir_portable_and_fallback(tmp_path: Path, monkeypatch):
    from app.config import resolve_default_data_dir

    # Writable runtime_dir should use <runtime_dir>/data
    portable = resolve_default_data_dir(runtime_dir=tmp_path)
    assert portable == tmp_path / "data"
    assert portable.exists()

    # Unwritable runtime_dir should fall back to LocalAppData/OCS-Bailian-Vision/data
    fallback_root = tmp_path / "local_app_data"

    def _fail_mkdir(self, *args, **kwargs):
        raise PermissionError("read-only dir")

    monkeypatch.setattr(Path, "mkdir", _fail_mkdir, raising=True)
    # Restore Path.mkdir for fallback path by testing via a read-only probe error on write_text instead
    monkeypatch.undo()

    orig_write_text = Path.write_text

    def _fail_probe(self, *args, **kwargs):
        if self.name == ".write_probe":
            raise PermissionError("cannot write next to exe")
        return orig_write_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", _fail_probe, raising=True)
    fallback = resolve_default_data_dir(
        runtime_dir=tmp_path / "readonly",
        local_app_data=str(fallback_root),
    )
    assert fallback == fallback_root / "OCS-Bailian-Vision" / "data"
    assert fallback.exists()


def test_default_models_and_list_models_endpoint(tmp_path: Path):
    client, _ = _make_test_client(tmp_path)

    cfg = client.get("/api/config").json()
    assert cfg["vision_model"] == "qwen3.7-plus"
    assert cfg["text_model"] == "qwen3.8-flash"

    # Without API key should return HTTP 400 with clear error
    err_res = client.post("/api/config/models", json={})
    assert err_res.status_code == 400
    assert err_res.json()["ok"] is False

    # With API key should return sorted models with vision_hint tags
    ok_res = client.post(
        "/api/config/models",
        json={"bailian_api_key": "sk-test-key-1234"},
    )
    assert ok_res.status_code == 200
    body = ok_res.json()
    assert body["ok"] is True
    assert body["count"] == 5
    ids = [m["id"] for m in body["models"]]
    assert ids[:4] == ["qwen4-max", "qwen3.7-plus", "qwen3.8-flash", "qwen3-vl-plus"]
    vision_map = {m["id"]: m["vision_hint"] for m in body["models"]}
    assert vision_map["qwen4-max"] is True
    assert vision_map["qwen3.7-plus"] is True
    assert vision_map["deepseek-v3"] is False


def test_models_status_and_auto_sync_endpoint(tmp_path: Path):
    client, _ = _make_test_client(tmp_path)

    status_res = client.get("/api/models/status")
    assert status_res.status_code == 200
    snap = status_res.json()
    assert snap["source"] == "builtin"
    assert "qwen3.7-plus" in snap["vision_presets"]

    # Sync with apply=True should fetch from FakeBailianClient and update saved models
    sync_res = client.post(
        "/api/models/sync",
        json={
            "bailian_api_key": "sk-test-key-1234",
            "strategy": "quality",
            "apply": True,
        },
    )
    assert sync_res.status_code == 200
    data = sync_res.json()
    assert data["ok"] is True
    assert data["applied"] is True
    # FakeBailianClient returns qwen4-max as highest version in _fetch_models_json
    assert data["config"]["vision_model"] == "qwen4-max"
    assert data["config"]["text_model"] == "qwen4-max"
    assert data["config"]["auto_model_strategy"] == "quality"
    assert (tmp_path / "models_cache.json").exists()


def test_ocs_connectivity_probe_head_and_get(tmp_path: Path):
    client, fake = _make_test_client(tmp_path)

    for path in ("/api/query", "/query", "/search"):
        h_res = client.head(f"{path}?t=1796220124428")
        assert h_res.status_code == 200

        g_res = client.get(f"{path}?t=1796220124428")
        assert g_res.status_code == 200
        assert g_res.json()["code"] == 1
        assert g_res.json()["status"] == "ok"

    # Probes must not call Bailian or pollute query logs
    assert len(fake.calls) == 0
    assert len(client.get("/api/logs").json()["items"]) == 0


def test_never_leak_reasoning_content_and_retry_without_thinking(tmp_path: Path):
    import json

    class ThinkingLeakSimulateClient(BailianClient):
        def __init__(self) -> None:
            super().__init__(max_concurrency=2)
            self.payloads: list[dict[str, Any]] = []

        async def _post_chat_completions(self, config, payload):
            self.payloads.append(payload)
            # First call simulates thinking exhausting max_tokens: content="" and reasoning_content="We need to determine..."
            if len(self.payloads) == 1:
                return {
                    "model": payload["model"],
                    "choices": [
                        {
                            "message": {
                                "content": "",
                                "reasoning_content": "We need to determine states: at 2 MPa, saturation temp is 212.417C...",
                            },
                            "finish_reason": "length",
                        }
                    ],
                }
            # Second call (automatic retry with enable_thinking=False) returns clean JSON
            return {
                "model": payload["model"],
                "choices": [
                    {
                        "message": {
                            "content": '{"answer": "未饱和水#过热蒸汽#2615.20", "analysis": "查表计算Q=h2-h1", "subject": "工程热力学"}'
                        }
                    }
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 30},
            }

    # Verify legacy config.json auto-upgrade for existing users
    legacy_cfg = tmp_path / "config.json"
    legacy_cfg.write_text(
        json.dumps({"max_tokens": 1024, "max_image_dimension": 1536, "timeout_seconds": 45.0}),
        encoding="utf-8",
    )

    fake = ThinkingLeakSimulateClient()
    app = create_app(
        config_path=legacy_cfg,
        db_path=tmp_path / "bank.db",
        bailian_client=fake,
    )
    client = TestClient(app)

    cfg = client.get("/api/config").json()
    assert cfg["max_tokens"] == 4096
    assert cfg["max_image_dimension"] == 2048
    assert cfg["enable_thinking"] is True
    assert cfg["thinking_budget"] == 2048

    res = client.post(
        "/api/query",
        json={
            "type": "completion",
            "title": "已知蒸汽200℃，2MPa，定压加热到500℃，初始（ ）状态，终了（ ）状态，热量（ ）kJ/kg。",
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["code"] == 1
    assert "We need to" not in data["answer"]
    assert data["answer"] == "未饱和水#过热蒸汽#2615.20"
    assert len(fake.payloads) == 2
    assert fake.payloads[0]["enable_thinking"] is True
    assert fake.payloads[0]["thinking_budget"] == 2048
    assert fake.payloads[1]["enable_thinking"] is False


def test_single_question_rethink_uses_full_res_image_and_updates_cache(tmp_path):
    import base64
    from io import BytesIO
    from PIL import Image

    class RethinkFakeClient:
        def __init__(self) -> None:
            self.calls: list[dict] = []

        async def solve(self, config, q_type, title, options, images, course_name=""):
            self.calls.append(
                {
                    "vision_model": config.vision_model,
                    "text_model": config.text_model,
                    "thinking_budget": config.thinking_budget,
                    "max_tokens": config.max_tokens,
                    "title": title,
                    "images": images,
                }
            )
            if len(self.calls) == 1:
                return BailianResponse(
                    answer="2614.00",
                    analysis="第一次初次计算",
                    raw_text="",
                    model=config.vision_model,
                    subject="工程热力学",
                )
            return BailianResponse(
                answer="2615.20",
                analysis=f"深度重算第{len(self.calls)}次",
                raw_text="",
                model=config.vision_model,
                subject="工程热力学",
            )

    # Create a large crisp 640x480 PNG image (> 180px thumbnail limit)
    buf = BytesIO()
    img = Image.new("RGB", (640, 480), color=(240, 248, 255))
    img.save(buf, format="PNG")
    data_url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

    fake = RethinkFakeClient()
    app = create_app(
        config_path=tmp_path / "config.json",
        db_path=tmp_path / "bank.db",
        bailian_client=fake,
    )
    client = TestClient(app)

    # 1. Initial query persists full-res image to tmp_path/images/
    r1 = client.post(
        "/api/query",
        json={
            "type": "completion",
            "title": "查表计算热量 [图片1]",
            "images": [data_url],
        },
    )
    assert r1.status_code == 200
    assert r1.json()["answer"] == "2614.00"
    saved_images = list((tmp_path / "images").glob("*"))
    assert len(saved_images) == 1

    # 2. Mark question saved with review metadata before rethinking
    q_list = client.get("/api/questions").json()["items"]
    assert len(q_list) == 1
    q_id = q_list[0]["id"]
    client.patch(
        f"/api/questions/{q_id}/review",
        json={
            "is_saved": True,
            "review_group": "工程热力学",
            "review_note": "易错查表题",
            "mastered": True,
        },
    )

    # 3. Single-question rethink with model override, higher budget, and hint
    rt = client.post(
        f"/api/questions/{q_id}/rethink",
        json={
            "model": "qwen4-max",
            "thinking_budget": 8192,
            "hint": "注意表头右侧 2.0MPa 列",
        },
    )
    assert rt.status_code == 200
    rt_data = rt.json()
    assert rt_data["ok"] is True
    assert rt_data["used_full_images"] is True
    assert rt_data["old_answer"] == "2614.00"
    assert rt_data["item"]["answer"] == "2615.20"
    assert rt_data["item"]["model"] == "qwen4-max"
    assert rt_data["item"]["source"] == "bailian"
    assert rt_data["item"]["is_saved"] is True
    assert rt_data["item"]["review_group"] == "工程热力学"
    assert rt_data["item"]["review_note"] == "易错查表题"
    assert rt_data["item"]["mastered"] is True

    # Verify fake client received full-res 640x480 image, overridden model, budget, and hint
    second_call = fake.calls[1]
    assert second_call["vision_model"] == "qwen4-max"
    assert second_call["thinking_budget"] == 8192
    assert second_call["max_tokens"] >= 8192
    assert "2.0MPa" in second_call["title"]
    assert len(second_call["images"]) == 1
    decoded_url = second_call["images"][0].data_url
    raw_b64 = decoded_url.split(",", 1)[1]
    rethink_pil = Image.open(BytesIO(base64.b64decode(raw_b64)))
    assert rethink_pil.size == (640, 480)

    # 4. Subsequent /api/query hits updated cache with new answer
    r_cached = client.post(
        "/api/query",
        json={
            "type": "completion",
            "title": "查表计算热量 [图片1]",
            "images": [data_url],
        },
    )
    assert r_cached.status_code == 200
    assert r_cached.json()["cache_hit"] is True
    assert r_cached.json()["answer"] == "2615.20"

    # 5. Also verify /api/logs/{log_id}/rethink works cleanly
    logs = client.get("/api/logs").json()["items"]
    assert len(logs) >= 1
    log_rt = client.post(
        f"/api/logs/{logs[0]['id']}/rethink",
        json={"model": "qwen4-max", "thinking_budget": 4096, "hint": ""},
    )
    assert log_rt.status_code == 200
    assert log_rt.json()["ok"] is True
    assert log_rt.json()["used_full_images"] is True
