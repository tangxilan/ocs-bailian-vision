"""FastAPI server providing OCS image-optimized query endpoint, SSE monitor, and web UI."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import Body, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .bailian_client import BailianClient
from .config import ConfigManager, RESOURCE_DIR
from .database import QuestionBankDB, compute_cache_key
from .image_processor import (
    clean_sentinel,
    load_processed_images_for_rethink,
    prepare_question_images,
    save_processed_images,
)
from .model_registry import ModelRegistry
from .ocs_adapter import (
    build_ocs_wrapper_config,
    normalize_options_text,
    normalize_question_type,
)
from .review_exporter import export_review_html, export_review_markdown
from .subject_classifier import (
    BUILTIN_SUBJECTS,
    evaluate_auto_save,
    resolve_question_subject,
    LEGACY_DISCIPLINE_BUCKETS,
    UNCONFIRMED_COURSE,
)


WEB_DIR = RESOURCE_DIR / "web"


class EventBus:
    """In-process pub/sub fan-out for live SSE log streaming."""

    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[str]] = set()

    def subscribe(self) -> asyncio.Queue[str]:
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=100)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[str]) -> None:
        self._subscribers.discard(q)

    async def publish(self, event_name: str, payload: dict[str, Any]) -> None:
        msg = f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
        stale: list[asyncio.Queue[str]] = []
        for q in list(self._subscribers):
            try:
                if q.full():
                    q.get_nowait()
                q.put_nowait(msg)
            except Exception:
                stale.append(q)
        for q in stale:
            self._subscribers.discard(q)


class QuestionCreatePayload(BaseModel):
    q_type: str = Field(default="unknown")
    title: str
    options: str = Field(default="")
    answer: str
    analysis: str = Field(default="")
    is_saved: bool = Field(default=False)
    review_group: str = Field(default="默认复习本")
    review_note: str = Field(default="")
    mastered: bool = Field(default=False)
    subject: str = Field(default="")


class QuestionUpdatePayload(BaseModel):
    q_type: str | None = None
    title: str | None = None
    options: str | None = None
    answer: str | None = None
    analysis: str | None = None
    is_saved: bool | None = None
    review_group: str | None = None
    review_note: str | None = None
    mastered: bool | None = None
    subject: str | None = None


class BatchSavePayload(BaseModel):
    ids: list[int] = Field(default_factory=list)
    is_saved: bool = True
    review_group: str | None = None


class BatchDeletePayload(BaseModel):
    ids: list[int] = Field(default_factory=list)


class ReclassifyQuestionsPayload(BaseModel):
    max_items: int = Field(default=500, ge=1, le=2000)


class ReviewPatchPayload(BaseModel):
    is_saved: bool | None = None
    review_group: str | None = None
    review_note: str | None = None
    mastered: bool | None = None


class SaveFromLogPayload(BaseModel):
    review_group: str = Field(default="默认复习本")
    review_note: str = Field(default="")


class ReviewExportPayload(BaseModel):
    ids: list[int] | None = None
    saved_only: bool = True
    review_group: str = Field(default="")
    format: str = Field(default="html")
    title: str = Field(default="OCS 错题与重点复习讲义")


class ReviewSubjectsPayload(BaseModel):
    auto_save_enabled: bool | None = None
    auto_save_all_subjects: bool | None = None
    auto_save_subjects: list[str] | None = None
    custom_subjects: list[str] | None = None


class TestConnectionPayload(BaseModel):
    bailian_api_key: str | None = None
    bailian_base_url: str | None = None
    vision_model: str | None = None
    text_model: str | None = None
    test_vision: bool = True


class ListModelsPayload(BaseModel):
    bailian_api_key: str | None = None
    bailian_base_url: str | None = None


class SyncModelsPayload(BaseModel):
    bailian_api_key: str | None = None
    bailian_base_url: str | None = None
    strategy: str | None = None
    apply: bool | None = None


class RethinkPayload(BaseModel):
    model: str | None = None
    thinking_budget: int | None = Field(default=None, ge=0, le=32768)
    hint: str = Field(default="")


def _check_query_auth(request: Request, api_token: str) -> None:
    if not api_token:
        return
    auth = request.headers.get("Authorization", "")
    token_hdr = request.headers.get("X-Token", "")
    query_tok = request.query_params.get("token", "")
    expected = f"Bearer {api_token}"
    if auth == expected or auth == api_token or token_hdr == api_token or query_tok == api_token:
        return
    raise HTTPException(status_code=401, detail="无效或缺失 API Token")


def create_app(
    config_path: Path | None = None,
    db_path: Path | None = None,
    bailian_client: BailianClient | None = None,
) -> FastAPI:
    """Application factory supporting isolated paths/clients for testing."""
    cfg_mgr = ConfigManager(config_path=config_path)
    db = QuestionBankDB(db_path=db_path)
    images_dir = db.db_path.parent / "images"
    client = bailian_client or BailianClient(max_concurrency=cfg_mgr.get().max_concurrency)
    cache_path = (db_path.parent / "models_cache.json") if db_path else None
    model_registry = ModelRegistry(cache_path=cache_path)
    bus = EventBus()

    async def _run_auto_sync(force: bool = False) -> None:
        cfg = cfg_mgr.get()
        if not cfg.auto_fetch_models or not cfg.bailian_api_key:
            return
        try:
            snap = await model_registry.sync(cfg, client, force=force)
            if cfg.auto_select_latest_models and snap.get("recommended"):
                rec = snap["recommended"]
                cfg_mgr.update(
                    {
                        "vision_model": rec["vision_model"],
                        "text_model": rec["text_model"],
                    }
                )
        except Exception:
            pass

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        stop_event = asyncio.Event()

        async def _auto_loop():
            await asyncio.sleep(0.5)
            await _run_auto_sync(force=False)
            while not stop_event.is_set():
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=3600.0)
                    break
                except asyncio.TimeoutError:
                    await _run_auto_sync(force=False)

        bg_task = asyncio.create_task(_auto_loop())
        try:
            yield
        finally:
            stop_event.set()
            bg_task.cancel()
            try:
                await bg_task
            except asyncio.CancelledError:
                pass

    app = FastAPI(title="OCS 百炼图文题库", version=__version__, lifespan=lifespan)
    app.state.cfg_mgr = cfg_mgr
    app.state.db = db
    app.state.bailian_client = client
    app.state.model_registry = model_registry
    app.state.bus = bus
    app.state.images_dir = images_dir

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    if WEB_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

    @app.get("/")
    async def index():
        index_file = WEB_DIR / "index.html"
        if not index_file.exists():
            return JSONResponse({"status": "ok", "msg": "Web UI not found"})
        return FileResponse(str(index_file))

    @app.get("/api/health")
    async def health():
        cfg = cfg_mgr.get()
        return {
            "status": "ok",
            "version": __version__,
            "port": cfg.port,
            "has_api_key": bool(cfg.bailian_api_key),
        }

    async def _handle_query(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        cfg = cfg_mgr.get()
        _check_query_auth(request, cfg.api_token)
        t0 = time.perf_counter()

        q_type = normalize_question_type(body.get("type") or body.get("q_type"))
        raw_title = clean_sentinel(body.get("title") or body.get("question") or "")
        raw_options = normalize_options_text(body.get("options"))
        sug_title = clean_sentinel(body.get("suggestion_title"))
        sug_options = normalize_options_text(body.get("suggestion_options"))
        course_name = str(
            body.get("course_name") or body.get("courseName") or body.get("course_title") or ""
        ).strip()
        raw_images = body.get("images")
        skip_cache = bool(body.get("skip_cache", False))

        eff_title, eff_options, processed_images = await prepare_question_images(
            raw_title=raw_title,
            raw_options=raw_options,
            suggestion_title=sug_title,
            suggestion_options=sug_options,
            raw_images=raw_images,
            config=cfg,
        )

        if not eff_title.strip():
            return {
                "code": 0,
                "msg": "题目为空",
                "question": "",
                "answer": "",
            }

        image_hashes = [img.sha256 for img in processed_images]
        image_thumbs = [img.thumbnail_url for img in processed_images]
        if processed_images:
            save_processed_images(processed_images, images_dir)
        cache_key = compute_cache_key(q_type, eff_title, eff_options, image_hashes)

        # 1. Cache lookup
        if cfg.enable_cache and not skip_cache:
            cached = db.find_cached(cache_key)
            if cached:
                latency_ms = int((time.perf_counter() - t0) * 1000)
                subject = resolve_question_subject(
                    cached.get("subject", ""), eff_title, eff_options,
                    cfg.custom_subjects, course_name,
                )
                should_auto_save, target_group = evaluate_auto_save(subject, cfg)
                auto_saved = False
                if subject != (cached.get("subject") or "") or (should_auto_save and not cached.get("is_saved")):
                    db.update_question(
                        cached["id"],
                        is_saved=True if should_auto_save else None,
                        review_group=target_group if should_auto_save else None,
                        subject=subject,
                    )
                    auto_saved = should_auto_save and not bool(cached.get("is_saved"))

                log_entry = db.add_log(
                    q_type=q_type,
                    title=eff_title,
                    options=eff_options,
                    answer=cached["answer"],
                    analysis=cached.get("analysis", ""),
                    image_thumbnails=image_thumbs or cached.get("image_thumbnails", []),
                    model=cached.get("model") or "cache",
                    cache_hit=True,
                    status="success",
                    latency_ms=latency_ms,
                    question_id=cached.get("id"),
                    subject=subject,
                )
                await bus.publish("query_log", {"log": log_entry, "stats": db.get_stats()})
                return {
                    "code": 1,
                    "question": raw_title or eff_title,
                    "answer": cached["answer"],
                    "analysis": cached.get("analysis", ""),
                    "model": cached.get("model") or "cache",
                    "subject": subject,
                    "auto_saved": auto_saved or bool(cached.get("is_saved")),
                    "cache_hit": True,
                    "image_count": len(processed_images),
                    "latency_ms": latency_ms,
                }

        # 2. Solve via Alibaba Cloud Bailian
        try:
            res = await client.solve(
                config=cfg,
                q_type=q_type,
                title=eff_title,
                options=eff_options,
                images=processed_images,
                course_name=course_name,
            )
            if not res.answer:
                raise RuntimeError("模型未返回有效答案")

            should_auto_save, target_group = evaluate_auto_save(res.subject, cfg)
            saved_q = db.upsert_question(
                q_type=q_type,
                title=eff_title,
                raw_title=raw_title or eff_title,
                options=eff_options,
                answer=res.answer,
                analysis=res.analysis,
                image_hashes=image_hashes,
                image_thumbnails=image_thumbs,
                model=res.model,
                source="bailian",
                cache_key=cache_key,
                is_saved=True if should_auto_save else None,
                review_group=target_group if should_auto_save else None,
                subject=res.subject,
            )

            latency_ms = int((time.perf_counter() - t0) * 1000)
            log_entry = db.add_log(
                q_type=q_type,
                title=eff_title,
                options=eff_options,
                answer=res.answer,
                analysis=res.analysis,
                image_thumbnails=image_thumbs,
                model=res.model,
                cache_hit=False,
                status="success",
                latency_ms=latency_ms,
                prompt_tokens=res.prompt_tokens,
                completion_tokens=res.completion_tokens,
                question_id=saved_q.get("id"),
                subject=res.subject,
            )
            await bus.publish("query_log", {"log": log_entry, "stats": db.get_stats()})
            return {
                "code": 1,
                "question": raw_title or eff_title,
                "answer": res.answer,
                "analysis": res.analysis,
                "model": res.model,
                "subject": res.subject,
                "auto_saved": bool(saved_q.get("is_saved")),
                "cache_hit": False,
                "image_count": len(processed_images),
                "latency_ms": latency_ms,
            }
        except Exception as exc:
            latency_ms = int((time.perf_counter() - t0) * 1000)
            err_msg = str(exc)
            model_used = (
                cfg.vision_model
                if (processed_images or cfg.use_vision_for_all)
                else cfg.text_model
            )
            log_entry = db.add_log(
                q_type=q_type,
                title=eff_title,
                options=eff_options,
                answer="",
                analysis="",
                image_thumbnails=image_thumbs,
                model=model_used,
                cache_hit=False,
                status="error",
                error_msg=err_msg,
                latency_ms=latency_ms,
            )
            await bus.publish("query_log", {"log": log_entry, "stats": db.get_stats()})
            return {
                "code": 0,
                "msg": err_msg,
                "question": raw_title or eff_title,
                "answer": "",
                "image_count": len(processed_images),
                "latency_ms": latency_ms,
            }

    @app.post("/api/query")
    @app.post("/query")
    @app.post("/search")
    async def query_endpoint(
        request: Request, body: dict[str, Any] = Body(default_factory=dict)
    ):
        return await _handle_query(request, body)

    @app.head("/api/query")
    @app.head("/query")
    @app.head("/search")
    async def query_probe_head():
        return Response(status_code=200)

    @app.get("/api/query")
    @app.get("/query")
    @app.get("/search")
    async def query_get_or_probe(request: Request):
        params = dict(request.query_params)
        if params.get("title") or params.get("question"):
            return await _handle_query(request, params)
        return {"code": 1, "status": "ok", "msg": "OCS Bailian Vision ready"}

    @app.get("/api/events")
    async def events(request: Request):
        queue = bus.subscribe()

        async def generator():
            try:
                init_payload = {
                    "stats": db.get_stats(),
                }
                yield f"event: init\ndata: {json.dumps(init_payload, ensure_ascii=False)}\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                        yield msg
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                bus.unsubscribe(queue)

        return StreamingResponse(
            generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/api/stats")
    async def get_stats():
        return db.get_stats()

    @app.get("/api/logs")
    async def list_logs(limit: int = Query(default=100, ge=1, le=500)):
        return {"items": db.list_logs(limit=limit)}

    @app.delete("/api/logs")
    async def clear_logs():
        removed = db.clear_logs()
        await bus.publish("logs_cleared", {"stats": db.get_stats()})
        return {"ok": True, "removed": removed}

    @app.get("/api/questions")
    async def list_questions(
        search: str = Query(default=""),
        filter: str = Query(default="all"),
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=20, ge=1, le=200),
        review_group: str = Query(default=""),
        saved_only: bool = Query(default=False),
    ):
        return db.list_questions(
            search=search,
            filter_type=filter,
            page=page,
            page_size=page_size,
            review_group=review_group,
            saved_only=saved_only,
        )

    @app.get("/api/questions/export")
    async def export_questions():
        items = db.export_questions()
        return {"count": len(items), "items": items}

    @app.get("/api/questions/subjects")
    async def list_question_subjects():
        return {"subjects": db.list_question_subjects()}

    @app.get("/api/questions/export/by-subject")
    async def export_questions_by_subject(
        subject: str = Query(default=""),
        format: str = Query(default="json"),
    ):
        """Export every question for one subject, or all subjects when subject is empty."""
        normalized_format = (format or "json").strip().lower()
        if normalized_format not in {"json", "csv"}:
            raise HTTPException(status_code=400, detail="导出格式仅支持 JSON 或 CSV")

        items = db.get_questions_for_export()
        if subject.strip():
            items = [item for item in items if (item.get("subject") or "").strip() == subject.strip()]
        safe_subject = "".join(
            char if char.isalnum() or char in "-_" else "_" for char in subject.strip()
        ) or "全部学科"
        filename_base = f"ocs_question_bank_{safe_subject}"

        if normalized_format == "csv":
            fields = [
                "id", "subject", "q_type", "title", "raw_title", "options",
                "answer", "analysis", "image_hashes", "image_thumbnails",
                "has_images", "image_count", "model", "source", "hit_count",
                "is_saved", "review_group", "review_note", "mastered",
                "created_at", "updated_at",
            ]
            buffer = io.StringIO(newline="")
            writer = csv.DictWriter(buffer, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            for item in items:
                row = dict(item)
                for key in ("image_hashes", "image_thumbnails"):
                    row[key] = json.dumps(row.get(key) or [], ensure_ascii=False)
                writer.writerow(row)
            content = ("\ufeff" + buffer.getvalue()).encode("utf-8")
            media_type = "text/csv; charset=utf-8"
            filename = f"{filename_base}.csv"
        else:
            content = json.dumps(items, ensure_ascii=False, indent=2).encode("utf-8")
            media_type = "application/json; charset=utf-8"
            filename = f"{filename_base}.json"

        return Response(
            content=content,
            media_type=media_type,
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
        )

    @app.post("/api/questions/import")
    async def import_questions(payload: Any = Body(...)):
        if isinstance(payload, dict):
            items = payload.get("items") or []
        elif isinstance(payload, list):
            items = payload
        else:
            raise HTTPException(status_code=400, detail="导入格式错误，需提供 JSON 数组或 {items: [...]}")
        count = db.import_questions(items)
        return {"ok": True, "imported": count}


    @app.post("/api/questions/reclassify")
    async def reclassify_existing_questions(payload: ReclassifyQuestionsPayload):
        """Reclassify only missing, unconfirmed, or legacy broad-bucket subjects."""
        cfg = cfg_mgr.get()
        if not cfg.bailian_api_key:
            raise HTTPException(status_code=400, detail="请先配置百炼 API Key")

        items = db.get_questions_for_export()
        candidates = [
            item for item in items
            if ((str(item.get("subject") or "").strip() in ("", UNCONFIRMED_COURSE)
                 or str(item.get("subject") or "").strip() in LEGACY_DISCIPLINE_BUCKETS)
                and (item.get("source") != "manual" or not str(item.get("subject") or "").strip()))
        ]
        targets = candidates[:payload.max_items]

        updated_count = 0
        confirmed_count = 0
        uncertain_count = 0
        errors: list[dict[str, Any]] = []
        for item in targets:
            try:
                course = await client.classify_course(
                    cfg,
                    title=str(item.get("title") or ""),
                    options=str(item.get("options") or ""),
                    answer=str(item.get("answer") or ""),
                    analysis=str(item.get("analysis") or ""),
                )
                course = course or UNCONFIRMED_COURSE
                if course != (item.get("subject") or ""):
                    db.update_question(item["id"], subject=course, source="classifier")
                    updated_count += 1
                if course == UNCONFIRMED_COURSE:
                    uncertain_count += 1
                else:
                    confirmed_count += 1
            except Exception as exc:
                errors.append({"id": item.get("id"), "error": str(exc)[:240]})
            await asyncio.sleep(0)

        await bus.publish("query_log", {"stats": db.get_stats()})
        return {
            "ok": True,
            "scanned": len(targets),
            "updated": updated_count,
            "classified": confirmed_count,
            "unconfirmed": uncertain_count,
            "failed": len(errors),
            "errors": errors[:20],
            "remaining_candidates": max(0, len(candidates) - len(targets)),
        }

    @app.post("/api/questions/batch-save")
    async def batch_save_questions(payload: BatchSavePayload):
        updated = db.set_saved_status(
            payload.ids, is_saved=payload.is_saved, review_group=payload.review_group
        )
        return {"ok": True, "updated": updated, "stats": db.get_stats()}

    @app.post("/api/questions/batch-delete")
    async def batch_delete_questions(payload: BatchDeletePayload):
        removed = db.delete_questions_batch(payload.ids)
        return {"ok": True, "removed": removed, "stats": db.get_stats()}

    @app.post("/api/questions")
    async def create_question(payload: QuestionCreatePayload):
        q = db.upsert_question(
            q_type=normalize_question_type(payload.q_type),
            title=payload.title.strip(),
            raw_title=payload.title.strip(),
            options=payload.options.strip(),
            answer=payload.answer.strip(),
            analysis=payload.analysis.strip(),
            model="manual",
            source="manual",
            is_saved=payload.is_saved,
            review_group=payload.review_group,
            review_note=payload.review_note.strip(),
            mastered=payload.mastered,
            subject=payload.subject,
        )
        return {"ok": True, "item": q}

    @app.put("/api/questions/{q_id}")
    async def update_question(q_id: int, payload: QuestionUpdatePayload):
        updated = db.update_question(
            q_id,
            q_type=normalize_question_type(payload.q_type)
            if payload.q_type is not None
            else None,
            title=payload.title.strip() if payload.title is not None else None,
            options=payload.options.strip() if payload.options is not None else None,
            answer=payload.answer.strip() if payload.answer is not None else None,
            analysis=payload.analysis.strip() if payload.analysis is not None else None,
            is_saved=payload.is_saved,
            review_group=payload.review_group,
            review_note=payload.review_note,
            mastered=payload.mastered,
            subject=payload.subject,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="题目不存在")
        return {"ok": True, "item": updated}

    @app.patch("/api/questions/{q_id}/review")
    async def patch_question_review(q_id: int, payload: ReviewPatchPayload):
        updated = db.update_question(
            q_id,
            is_saved=payload.is_saved,
            review_group=payload.review_group,
            review_note=payload.review_note,
            mastered=payload.mastered,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="题目不存在")
        return {"ok": True, "item": updated, "stats": db.get_stats()}

    @app.post("/api/logs/{log_id}/save")
    async def save_log_to_review(
        log_id: int, payload: SaveFromLogPayload = Body(default_factory=SaveFromLogPayload)
    ):
        saved = db.save_from_log(
            log_id,
            review_group=payload.review_group,
            review_note=payload.review_note,
        )
        if not saved:
            raise HTTPException(status_code=404, detail="无法保存该记录（记录不存在或无有效答案）")
        return {"ok": True, "item": saved, "stats": db.get_stats()}

    async def _rethink_question_obj(
        q: dict[str, Any], payload: RethinkPayload
    ) -> dict[str, Any]:
        cfg = cfg_mgr.get()
        temp_cfg = cfg.model_copy(deep=True)
        model_override = (payload.model or "").strip()
        if model_override:
            temp_cfg.vision_model = model_override
            temp_cfg.text_model = model_override
        budget = (
            payload.thinking_budget
            if payload.thinking_budget is not None
            else max(int(cfg.thinking_budget or 2048), 4096)
        )
        temp_cfg.enable_thinking = budget > 0
        temp_cfg.thinking_budget = budget
        temp_cfg.max_tokens = max(int(cfg.max_tokens or 4096), 8192)

        rethink_images, used_full_images = load_processed_images_for_rethink(
            image_hashes=q.get("image_hashes") or [],
            fallback_thumbnails=q.get("image_thumbnails") or [],
            images_dir=images_dir,
        )

        hint = (payload.hint or "").strip()
        solve_title = q["title"]
        if hint:
            solve_title = f"{solve_title}\n\n[人工补充/纠错提示]：{hint}"

        t0 = time.perf_counter()
        try:
            res = await client.solve(
                config=temp_cfg,
                q_type=q["q_type"],
                title=solve_title,
                options=q.get("options", ""),
                images=rethink_images,
            )
            if not res.answer:
                raise RuntimeError("模型未返回有效答案")
        except HTTPException:
            raise
        except Exception as exc:
            latency_ms = int((time.perf_counter() - t0) * 1000)
            used_model = (
                temp_cfg.vision_model if rethink_images else temp_cfg.text_model
            )
            err_log = db.add_log(
                q_type=q["q_type"],
                title=q["title"],
                options=q.get("options", ""),
                answer="",
                analysis="",
                image_thumbnails=q.get("image_thumbnails") or [],
                model=used_model,
                cache_hit=False,
                status="error",
                error_msg=str(exc),
                latency_ms=latency_ms,
                question_id=q["id"],
                subject=q.get("subject", ""),
            )
            await bus.publish("query_log", {"log": err_log, "stats": db.get_stats()})
            raise HTTPException(status_code=502, detail=f"重新思考失败: {exc}") from exc

        old_answer = q.get("answer", "")
        old_analysis = q.get("analysis", "")
        new_subject = res.subject or q.get("subject", "")
        updated = db.update_question(
            q["id"],
            answer=res.answer,
            analysis=res.analysis,
            subject=new_subject,
            model=res.model,
            source="bailian",
        )
        latency_ms = int((time.perf_counter() - t0) * 1000)
        log_entry = db.add_log(
            q_type=q["q_type"],
            title=q["title"],
            options=q.get("options", ""),
            answer=res.answer,
            analysis=res.analysis,
            image_thumbnails=q.get("image_thumbnails") or [],
            model=res.model,
            cache_hit=False,
            status="success",
            latency_ms=latency_ms,
            prompt_tokens=res.prompt_tokens,
            completion_tokens=res.completion_tokens,
            question_id=q["id"],
            subject=new_subject,
        )
        await bus.publish("query_log", {"log": log_entry, "stats": db.get_stats()})
        return {
            "ok": True,
            "old_answer": old_answer,
            "old_analysis": old_analysis,
            "item": updated,
            "latency_ms": latency_ms,
            "used_full_images": used_full_images,
            "stats": db.get_stats(),
        }

    @app.post("/api/questions/{q_id}/rethink")
    async def rethink_question(
        q_id: int, payload: RethinkPayload = Body(default_factory=RethinkPayload)
    ):
        q = db.get_question(q_id)
        if not q:
            raise HTTPException(status_code=404, detail="题目不存在")
        return await _rethink_question_obj(q, payload)

    @app.post("/api/logs/{log_id}/rethink")
    async def rethink_log(
        log_id: int, payload: RethinkPayload = Body(default_factory=RethinkPayload)
    ):
        log = db.get_log(log_id)
        if not log:
            raise HTTPException(status_code=404, detail="记录不存在")
        q = db.get_question(log["question_id"]) if log.get("question_id") else None
        if not q:
            title = (log.get("title") or "").strip()
            if not title:
                raise HTTPException(status_code=404, detail="该记录没有有效题干，无法重新思考")
            q = db.upsert_question(
                q_type=log.get("q_type") or "single",
                title=title,
                raw_title=title,
                options=log.get("options") or "",
                answer=log.get("answer") or "",
                analysis=log.get("analysis") or "",
                image_thumbnails=log.get("image_thumbnails") or [],
                model=log.get("model") or "",
                source="bailian",
                subject=log.get("subject") or "",
            )
        return await _rethink_question_obj(q, payload)

    @app.get("/api/review/groups")
    async def list_review_groups():
        return {"groups": db.list_review_groups()}

    @app.get("/api/review/subjects")
    async def get_review_subjects():
        cfg = cfg_mgr.get()
        return {
            "builtin_subjects": BUILTIN_SUBJECTS,
            "custom_subjects": cfg.custom_subjects,
            "auto_save_enabled": cfg.auto_save_enabled,
            "auto_save_all_subjects": cfg.auto_save_all_subjects,
            "auto_save_subjects": cfg.auto_save_subjects,
        }

    @app.put("/api/review/subjects")
    async def update_review_subjects(payload: ReviewSubjectsPayload):
        patch: dict[str, Any] = {}
        if payload.auto_save_enabled is not None:
            patch["auto_save_enabled"] = payload.auto_save_enabled
        if payload.auto_save_all_subjects is not None:
            patch["auto_save_all_subjects"] = payload.auto_save_all_subjects
        if payload.auto_save_subjects is not None:
            patch["auto_save_subjects"] = [
                str(s).strip() for s in payload.auto_save_subjects if str(s).strip()
            ]
        if payload.custom_subjects is not None:
            patch["custom_subjects"] = [
                str(s).strip()
                for s in payload.custom_subjects
                if str(s).strip() and str(s).strip() not in BUILTIN_SUBJECTS
            ]
        updated = cfg_mgr.update(patch)
        return {
            "ok": True,
            "builtin_subjects": BUILTIN_SUBJECTS,
            "custom_subjects": updated.custom_subjects,
            "auto_save_enabled": updated.auto_save_enabled,
            "auto_save_all_subjects": updated.auto_save_all_subjects,
            "auto_save_subjects": updated.auto_save_subjects,
        }

    @app.post("/api/review/auto-save-existing")
    async def auto_save_existing():
        cfg = cfg_mgr.get()
        count = db.auto_save_existing_by_subjects(cfg)
        return {"ok": True, "saved": count, "stats": db.get_stats()}

    @app.post("/api/review/export")
    async def export_review_notebook(payload: ReviewExportPayload):
        items = db.get_questions_for_export(
            q_ids=payload.ids,
            saved_only=payload.saved_only if not payload.ids else False,
            review_group=payload.review_group,
        )
        fmt = (payload.format or "html").strip().lower()
        doc_title = (payload.title or "OCS 错题与重点复习讲义").strip()
        if fmt == "markdown" or fmt == "md":
            content = export_review_markdown(items, title=doc_title)
            filename = "ocs_review_notebook.md"
            media_type = "text/markdown; charset=utf-8"
        elif fmt == "json":
            content = json.dumps(items, ensure_ascii=False, indent=2)
            filename = "ocs_review_notebook.json"
            media_type = "application/json; charset=utf-8"
        else:
            content = export_review_html(items, title=doc_title)
            filename = "ocs_review_notebook.html"
            media_type = "text/html; charset=utf-8"

        return Response(
            content=content.encode("utf-8"),
            media_type=media_type,
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"
            },
        )

    @app.delete("/api/questions/{q_id}")
    async def delete_question(q_id: int):
        ok = db.delete_question(q_id)
        if not ok:
            raise HTTPException(status_code=404, detail="题目不存在")
        return {"ok": True}

    @app.delete("/api/questions")
    async def clear_questions():
        removed = db.clear_questions()
        return {"ok": True, "removed": removed}

    @app.get("/api/config")
    async def get_config():
        return cfg_mgr.get_public_dict()

    @app.put("/api/config")
    async def update_config(patch: dict[str, Any] = Body(default_factory=dict)):
        prev_cfg = cfg_mgr.get()
        updated = cfg_mgr.update(patch)
        if (
            updated.auto_fetch_models
            and updated.bailian_api_key
            and (
                updated.bailian_api_key != prev_cfg.bailian_api_key
                or updated.bailian_base_url != prev_cfg.bailian_base_url
            )
        ):
            asyncio.create_task(_run_auto_sync(force=True))
        return {"ok": True, "config": cfg_mgr.get_public_dict()}

    @app.get("/api/models/status")
    async def get_models_status():
        cfg = cfg_mgr.get()
        return model_registry.get_snapshot(cfg.auto_model_strategy)

    @app.post("/api/models/sync")
    async def sync_models(payload: SyncModelsPayload = Body(default_factory=SyncModelsPayload)):
        cfg = cfg_mgr.get()
        if payload.bailian_api_key and "****" not in payload.bailian_api_key:
            cfg.bailian_api_key = payload.bailian_api_key.strip()
        if payload.bailian_base_url:
            cfg.bailian_base_url = payload.bailian_base_url.strip().rstrip("/")
        if payload.strategy in ("balanced", "quality", "speed"):
            cfg.auto_model_strategy = payload.strategy

        try:
            snap = await model_registry.sync(cfg, client, force=True)
            should_apply = (
                payload.apply
                if payload.apply is not None
                else cfg.auto_select_latest_models
            )
            if should_apply and snap.get("recommended"):
                rec = snap["recommended"]
                patch: dict[str, Any] = {
                    "vision_model": rec["vision_model"],
                    "text_model": rec["text_model"],
                }
                if payload.strategy in ("balanced", "quality", "speed"):
                    patch["auto_model_strategy"] = payload.strategy
                cfg_mgr.update(patch)
            return {
                "ok": True,
                "applied": bool(should_apply),
                "snapshot": snap,
                "config": cfg_mgr.get_public_dict(),
            }
        except Exception as exc:
            return JSONResponse(
                status_code=400,
                content={"ok": False, "error": str(exc)},
            )

    @app.post("/api/config/test")
    async def test_config(payload: TestConnectionPayload = Body(default_factory=TestConnectionPayload)):
        cfg = cfg_mgr.get()
        if payload.bailian_api_key and "****" not in payload.bailian_api_key:
            cfg.bailian_api_key = payload.bailian_api_key.strip()
        if payload.bailian_base_url:
            cfg.bailian_base_url = payload.bailian_base_url.strip().rstrip("/")
        if payload.vision_model:
            cfg.vision_model = payload.vision_model.strip()
        if payload.text_model:
            cfg.text_model = payload.text_model.strip()

        try:
            res = await client.test_connection(cfg, test_vision=payload.test_vision)
            return res
        except Exception as exc:
            return JSONResponse(
                status_code=400,
                content={"ok": False, "error": str(exc)},
            )

    @app.post("/api/config/models")
    async def list_models(payload: ListModelsPayload = Body(default_factory=ListModelsPayload)):
        cfg = cfg_mgr.get()
        if payload.bailian_api_key and "****" not in payload.bailian_api_key:
            cfg.bailian_api_key = payload.bailian_api_key.strip()
        if payload.bailian_base_url:
            cfg.bailian_base_url = payload.bailian_base_url.strip().rstrip("/")

        try:
            models = await client.list_models(cfg)
            return {"ok": True, "count": len(models), "models": models}
        except Exception as exc:
            return JSONResponse(
                status_code=400,
                content={"ok": False, "error": str(exc)},
            )

    @app.get("/api/ocs-config")
    async def get_ocs_config():
        cfg = cfg_mgr.get()
        wrappers = build_ocs_wrapper_config(cfg)
        return {
            "wrappers": wrappers,
            "json_text": json.dumps(wrappers, ensure_ascii=False, indent=2),
        }

    return app


app = create_app()
