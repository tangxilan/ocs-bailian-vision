"""Async Alibaba Cloud Bailian (OpenAI-compatible) multimodal client."""

from __future__ import annotations

import asyncio
import base64
import time
from dataclasses import dataclass
from io import BytesIO
from typing import Any

import httpx
from PIL import Image, ImageDraw

from .answer_parser import build_prompts, parse_and_normalize_answer
from .config import AppConfig
from .image_processor import ProcessedImage


@dataclass
class BailianResponse:
    """Normalized response returned from Bailian Chat Completions."""

    answer: str
    analysis: str
    raw_text: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0


def _extract_message_text(data: dict[str, Any]) -> str:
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
    reasoning = msg.get("reasoning_content")
    if isinstance(reasoning, str) and reasoning.strip():
        return reasoning.strip()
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

    async def solve(
        self,
        config: AppConfig,
        q_type: str,
        title: str,
        options: str,
        images: list[ProcessedImage],
    ) -> BailianResponse:
        """Solve a single question using Bailian vision or text model."""
        use_vision = bool(images) or config.use_vision_for_all
        model = (config.vision_model if use_vision else config.text_model).strip()
        if not model:
            model = "qwen-vl-max" if use_vision else "qwen-plus"

        system_prompt, user_prompt = build_prompts(
            q_type=q_type,
            title=title,
            options=options,
            image_count=len(images),
            custom_system_prompt=config.custom_system_prompt,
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
            "max_tokens": config.max_tokens,
        }

        data = await self._post_chat_completions(config, payload)
        raw_text = _extract_message_text(data)
        if not raw_text:
            raise RuntimeError("百炼模型返回空内容，请检查模型名称或配额。")

        answer, analysis = parse_and_normalize_answer(raw_text, q_type, options)
        usage = data.get("usage") or {}
        return BailianResponse(
            answer=answer,
            analysis=analysis,
            raw_text=raw_text,
            model=data.get("model") or model,
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
        )

    async def test_connection(
        self, config: AppConfig, test_vision: bool = True
    ) -> dict[str, Any]:
        """Verify Bailian text and multimodal vision connectivity."""
        result: dict[str, Any] = {"ok": False, "text": None, "vision": None}

        # Text model test
        t0 = time.perf_counter()
        text_payload = {
            "model": config.text_model or "qwen-plus",
            "messages": [{"role": "user", "content": "请只回复：OK"}],
            "temperature": 0.0,
            "max_tokens": 32,
        }
        text_data = await self._post_chat_completions(config, text_payload)
        result["text"] = {
            "model": text_data.get("model") or config.text_model,
            "reply": _extract_message_text(text_data),
            "latency_ms": int((time.perf_counter() - t0) * 1000),
        }

        if test_vision:
            t1 = time.perf_counter()
            png_url = _create_test_png_data_url()
            vision_payload = {
                "model": config.vision_model or "qwen-vl-max",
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
                "max_tokens": 32,
            }
            vision_data = await self._post_chat_completions(config, vision_payload)
            result["vision"] = {
                "model": vision_data.get("model") or config.vision_model,
                "reply": _extract_message_text(vision_data),
                "latency_ms": int((time.perf_counter() - t1) * 1000),
            }

        result["ok"] = True
        return result
