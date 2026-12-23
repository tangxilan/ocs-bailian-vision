"""Async Alibaba Cloud Bailian (OpenAI-compatible) multimodal client."""

from __future__ import annotations

import asyncio
import base64
import json
import time
from dataclasses import dataclass
from io import BytesIO
from typing import Any
from urllib.parse import urlparse

import httpx
from PIL import Image, ImageDraw

from .answer_parser import (
    build_prompts,
    extract_subject_from_raw,
    parse_and_normalize_answer,
)
from .config import AppConfig
from .image_processor import ProcessedImage
from .subject_classifier import (
    LEGACY_DISCIPLINE_BUCKETS,
    get_all_candidate_subjects,
    resolve_question_subject,
)

_VISION_HINT_KEYWORDS = (
    "qwen4",
    "qwen3.8",
    "qwen3.7",
    "qwen3.5",
    "vl",
    "omni",
    "ocr",
    "qvq",
    "gui",
)
_FLAGSHIP_PRIORITY = (
    "qwen4-max",
    "qwen3.7-plus",
    "qwen3.8-flash",
    "qwen3.5-plus",
    "qwen3-vl-plus",
    "qwen3.8-omni-flash",
    "qwen3.5-ocr",
    "qwen-vl-max",
    "qwen-vl-plus",
    "qwen-plus",
)


def _is_vision_hint(model_id: str) -> bool:
    low = model_id.lower()
    return any(kw in low for kw in _VISION_HINT_KEYWORDS)


def _model_sort_key(item: dict[str, Any]) -> tuple[int, int, str]:
    mid = item["id"]
    low = mid.lower()
    if low in _FLAGSHIP_PRIORITY:
        return (0, _FLAGSHIP_PRIORITY.index(low), low)
    if low.startswith("qwen"):
        return (1, 0 if item.get("vision_hint") else 1, low)
    return (2, 0, low)


@dataclass
class BailianResponse:
    """Normalized response returned from Bailian Chat Completions."""

    answer: str
    analysis: str
    raw_text: str
    model: str
    subject: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0


def _extract_message_text(data: dict[str, Any]) -> str:
    """Extract final message.content only; never fall back to raw reasoning_content."""
    choices = data.get("choices") or []
    if not choices:
        return ""
    msg = choices[0].get("message") or {}
    content = msg.get("content")
    if isinstance(content, str) and content.strip():
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text") or ""))
            elif isinstance(block, str):
                parts.append(block)
        joined = "".join(parts).strip()
        if joined:
            return joined
    return ""


def _create_test_png_data_url() -> str:
    """Create a crisp 140x64 PNG containing '42' for vision model ping tests."""
    img = Image.new("RGB", (140, 64), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    # Draw bold geometric digits '42' without relying on external font files.
    # '4'
    draw.line([(28, 14), (28, 38), (54, 38)], fill=(0, 0, 0), width=5)
    draw.line([(48, 14), (48, 50)], fill=(0, 0, 0), width=5)
    # '2'
    draw.line([(74, 16), (104, 16), (104, 32), (74, 32), (74, 48), (106, 48)], fill=(0, 0, 0), width=5)
    buf = BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"


class BailianClient:
    """Concurrency-limited async client for Alibaba Cloud Bailian."""

    def __init__(self, max_concurrency: int = 3) -> None:
        self._max_concurrency = max(1, max_concurrency)
        self._semaphore = asyncio.Semaphore(self._max_concurrency)

    def _get_semaphore(self, target_concurrency: int) -> asyncio.Semaphore:
        target = max(1, target_concurrency)
        if target != self._max_concurrency:
            self._max_concurrency = target
            self._semaphore = asyncio.Semaphore(target)
        return self._semaphore

    async def _post_chat_completions(
        self,
        config: AppConfig,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        if not config.bailian_api_key:
            raise ValueError("未配置阿里云百炼 API Key，请先在「百炼配置」页面填写并保存。")

        base_url = (config.bailian_base_url or "https://dashscope.aliyuncs.com/compatible-mode/v1").rstrip("/")
        url = f"{base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {config.bailian_api_key}",
            "Content-Type": "application/json",
        }

        sem = self._get_semaphore(config.max_concurrency)
        async with sem:
            async with httpx.AsyncClient(timeout=config.timeout_seconds) as client:
                last_error: Exception | None = None
                for attempt in range(2):
                    try:
                        resp = await client.post(url, headers=headers, json=payload)
                        if resp.status_code in (429, 500, 502, 503, 504) and attempt == 0:
                            await asyncio.sleep(1.0)
                            continue
                        if resp.status_code >= 400:
                            detail = resp.text[:400]
                            raise RuntimeError(
                                f"百炼 API 请求失败 ({resp.status_code}): {detail}"
                            )
                        return resp.json()
                    except (httpx.TimeoutException, httpx.ConnectError) as exc:
                        last_error = exc
                        if attempt == 0:
                            await asyncio.sleep(0.8)
                            continue
                        raise RuntimeError(f"百炼 API 网络异常: {exc}") from exc
                if last_error:
                    raise RuntimeError(f"百炼 API 请求失败: {last_error}")
                raise RuntimeError("百炼 API 请求失败")

    async def _post_chat_completions_stream(
        self,
        config: AppConfig,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Streaming fallback for models requiring stream=True; collects delta.content only."""
        base_url = (config.bailian_base_url or "https://dashscope.aliyuncs.com/compatible-mode/v1").rstrip("/")
        url = f"{base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {config.bailian_api_key}",
            "Content-Type": "application/json",
        }
        stream_payload = dict(payload)
        stream_payload["stream"] = True
        stream_payload["stream_options"] = {"include_usage": True}

        sem = self._get_semaphore(config.max_concurrency)
        content_parts: list[str] = []
        usage: dict[str, Any] = {}
        model_name = payload.get("model", "")

        async with sem:
            async with httpx.AsyncClient(timeout=config.timeout_seconds) as client:
                async with client.stream("POST", url, headers=headers, json=stream_payload) as resp:
                    if resp.status_code >= 400:
                        raw_err = await resp.aread()
                        raise RuntimeError(
                            f"百炼 API 请求失败 ({resp.status_code}): {raw_err.decode('utf-8', 'ignore')[:400]}"
                        )
                    async for line in resp.aiter_lines():
                        s = line.strip()
                        if not s or not s.startswith("data:"):
                            continue
                        chunk_str = s[5:].strip()
                        if chunk_str == "[DONE]":
                            break
                        try:
                            chunk = json.loads(chunk_str)
                        except Exception:
                            continue
                        if chunk.get("model"):
                            model_name = chunk["model"]
                        if chunk.get("usage"):
                            usage = chunk["usage"]
                        choices = chunk.get("choices") or []
                        if choices:
                            delta = choices[0].get("delta") or {}
                            if isinstance(delta.get("content"), str):
                                content_parts.append(delta["content"])

        return {
            "model": model_name,
            "choices": [{"message": {"content": "".join(content_parts)}}],
            "usage": usage,
        }

    async def _call_with_thinking_compat(
        self,
        config: AppConfig,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Send chat completion, gracefully adapting if model rejects thinking params or requires stream."""
        try:
            return await self._post_chat_completions(config, payload)
        except RuntimeError as exc:
            err_low = str(exc).lower()
            if "400" in err_low and "stream" in err_low and (
                "enable_thinking" in err_low or "only support stream" in err_low or "streaming" in err_low
            ):
                return await self._post_chat_completions_stream(config, payload)
            if "400" in err_low and (
                "enable_thinking" in err_low or "thinking_budget" in err_low
            ):
                stripped = {
                    k: v
                    for k, v in payload.items()
                    if k not in ("enable_thinking", "thinking_budget")
                }
                return await self._post_chat_completions(config, stripped)
            raise

    async def solve(
        self,
        config: AppConfig,
        q_type: str,
        title: str,
        options: str,
        images: list[ProcessedImage],
        course_name: str = "",
    ) -> BailianResponse:
        """Solve a single question using Bailian vision or text model."""
        use_vision = bool(images) or config.use_vision_for_all
        model = (config.vision_model if use_vision else config.text_model).strip()
        if not model:
            model = "qwen3.7-plus" if use_vision else "qwen3.8-flash"

        system_prompt, user_prompt = build_prompts(
            q_type=q_type,
            title=title,
            options=options,
            image_count=len(images),
            custom_system_prompt=config.custom_system_prompt,
            subject_candidates=get_all_candidate_subjects(config.custom_subjects),
            course_name=course_name,
        )

        if images:
            user_content: Any = [{"type": "text", "text": user_prompt}]
            for img in images:
                user_content.append({"type": "text", "text": f"[图片{img.index}]："})
                user_content.append(
                    {"type": "image_url", "image_url": {"url": img.data_url}}
                )
        else:
            user_content = user_prompt

        payload: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            "temperature": config.temperature,
            "max_tokens": max(config.max_tokens, config.thinking_budget + 1024)
            if config.enable_thinking
            else config.max_tokens,
            "enable_thinking": bool(config.enable_thinking),
        }
        if config.enable_thinking:
            payload["thinking_budget"] = config.thinking_budget

        data = await self._call_with_thinking_compat(config, payload)
        raw_text = _extract_message_text(data)

        # If thinking exhausted tokens or produced empty content, retry once without thinking
        if not raw_text and config.enable_thinking:
            fallback_payload = {
                "model": model,
                "messages": payload["messages"],
                "temperature": config.temperature,
                "max_tokens": max(config.max_tokens, 2048),
                "enable_thinking": False,
            }
            data = await self._call_with_thinking_compat(config, fallback_payload)
            raw_text = _extract_message_text(data)

        if not raw_text:
            raise RuntimeError("百炼模型未输出最终答案（思考过程可能超出字数限制），建议调大 max_tokens 或关闭深度思考。")

        answer, analysis = parse_and_normalize_answer(raw_text, q_type, options)
        ai_subject = extract_subject_from_raw(raw_text)
        subject = resolve_question_subject(
            ai_subject, title, options, config.custom_subjects, course_name
        )
        usage = data.get("usage") or {}
        return BailianResponse(
            answer=answer,
            analysis=analysis,
            raw_text=raw_text,
            model=data.get("model") or model,
            subject=subject,
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
        )


    async def classify_course(
        self,
        config: AppConfig,
        title: str,
        options: str = "",
        answer: str = "",
        analysis: str = "",
    ) -> str:
        """Classify an existing question into a concrete course without rewriting its answer."""
        model = (config.text_model or "").strip() or "qwen3.8-flash"
        courses = get_all_candidate_subjects(config.custom_subjects)
        system = (
            "你是大学课程题库分类助手。只判断题目属于哪一门具体课程，不解题、不修改答案。"
            "优先从给定课程清单中选一个；只有确实无法匹配时才给出合理的具体课程名；"
            "不得输出数学、计算机、工科等宽泛学科门类。信息不足时必须输出“待确认”。"
            '只输出 JSON：{"subject":"课程名称"}。'
        )
        user = (
            "课程清单：" + ("、".join(courses) if courses else "（暂无，请判断具体课程）")
            + "\n题目：" + title[:5000]
            + "\n选项：" + options[:3000]
            + "\n已有答案：" + answer[:2000]
            + "\n已有解析：" + analysis[:2000]
        )
        payload: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0.0,
            "max_tokens": 256,
            "enable_thinking": False,
        }
        data = await self._call_with_thinking_compat(config, payload)
        raw = _extract_message_text(data)
        subject = extract_subject_from_raw(raw)
        if not subject:
            try:
                parsed = json.loads(raw)
                subject = str(parsed.get("subject") or "") if isinstance(parsed, dict) else ""
            except (ValueError, TypeError):
                subject = ""
        if subject.strip() in LEGACY_DISCIPLINE_BUCKETS:
            subject = ""
        return resolve_question_subject(
            subject, title, options, config.custom_subjects
        )

    async def test_connection(
        self, config: AppConfig, test_vision: bool = True
    ) -> dict[str, Any]:
        """Verify Bailian text and multimodal vision connectivity."""
        result: dict[str, Any] = {"ok": False, "text": None, "vision": None}

        # Text model test
        t0 = time.perf_counter()
        text_payload = {
            "model": config.text_model or "qwen3.8-flash",
            "messages": [{"role": "user", "content": "请只回复：OK"}],
            "temperature": 0.0,
            "max_tokens": 64,
            "enable_thinking": False,
        }
        text_data = await self._call_with_thinking_compat(config, text_payload)
        result["text"] = {
            "model": text_data.get("model") or config.text_model,
            "reply": _extract_message_text(text_data),
            "latency_ms": int((time.perf_counter() - t0) * 1000),
        }

        if test_vision:
            t1 = time.perf_counter()
            png_url = _create_test_png_data_url()
            vision_payload = {
                "model": config.vision_model or "qwen3.7-plus",
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "image_url", "image_url": {"url": png_url}},
                            {"type": "text", "text": "图片中显示的数字是什么？请只回答数字。"},
                        ],
                    }
                ],
                "temperature": 0.0,
                "max_tokens": 64,
                "enable_thinking": False,
            }
            vision_data = await self._call_with_thinking_compat(config, vision_payload)
            result["vision"] = {
                "model": vision_data.get("model") or config.vision_model,
                "reply": _extract_message_text(vision_data),
                "latency_ms": int((time.perf_counter() - t1) * 1000),
            }

        result["ok"] = True
        return result

    async def _fetch_models_json(
        self, config: AppConfig, url: str
    ) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {config.bailian_api_key}"}
        async with httpx.AsyncClient(timeout=config.timeout_seconds) as client:
            resp = await client.get(url, headers=headers)
            if resp.status_code >= 400:
                raise RuntimeError(
                    f"拉取模型列表失败 ({resp.status_code}): {resp.text[:300]}"
                )
            return resp.json()

    @staticmethod
    def _extract_models_from_payload(payload: dict[str, Any]) -> list[dict[str, Any]]:
        raw_items: list[Any] = []
        if isinstance(payload.get("data"), list):
            raw_items = payload["data"]
        elif isinstance(payload.get("models"), list):
            raw_items = payload["models"]
        elif isinstance(payload.get("output"), dict) and isinstance(
            payload["output"].get("models"), list
        ):
            raw_items = payload["output"]["models"]

        seen: set[str] = set()
        normalized: list[dict[str, Any]] = []
        for entry in raw_items:
            if not isinstance(entry, dict):
                continue
            mid = str(entry.get("id") or entry.get("model") or "").strip()
            if not mid or mid in seen:
                continue
            seen.add(mid)
            owned_by = str(
                entry.get("owned_by") or entry.get("provider") or "aliyun"
            ).strip()
            normalized.append(
                {
                    "id": mid,
                    "owned_by": owned_by,
                    "vision_hint": _is_vision_hint(mid),
                }
            )
        normalized.sort(key=_model_sort_key)
        return normalized

    async def list_models(self, config: AppConfig) -> list[dict[str, Any]]:
        """Fetch available models from Bailian OpenAI-compatible or Model Studio API."""
        if not config.bailian_api_key:
            raise ValueError("未配置阿里云百炼 API Key，请先填写 API Key。")

        base_url = (
            config.bailian_base_url
            or "https://dashscope.aliyuncs.com/compatible-mode/v1"
        ).rstrip("/")
        parsed = urlparse(base_url)
        origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else ""

        candidates = [f"{base_url}/models"]
        if origin:
            candidates.append(f"{origin}/api/v1/models?page_size=100")

        last_err: Exception | None = None
        for url in candidates:
            try:
                data = await self._fetch_models_json(config, url)
                models = self._extract_models_from_payload(data)
                if models:
                    return models
            except Exception as exc:
                last_err = exc

        if last_err:
            raise RuntimeError(str(last_err))
        raise RuntimeError("未能从百炼接口获取到可用模型列表，请检查 Base URL 与 API Key 地域是否匹配。")
