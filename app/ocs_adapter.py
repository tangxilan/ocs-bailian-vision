"""OCS 4.x / 5.0 AnswererWrapper configuration generator & request normalizer."""

from __future__ import annotations

from typing import Any

from .config import AppConfig
from .image_processor import clean_sentinel


_TYPE_MAP = {
    "single": "single",
    "radio": "single",
    "单选题": "single",
    "单选": "single",
    "multiple": "multiple",
    "checkbox": "multiple",
    "多选题": "multiple",
    "多选": "multiple",
    "judgement": "judgement",
    "judgment": "judgement",
    "judge": "judgement",
    "判断题": "judgement",
    "判断": "judgement",
    "completion": "completion",
    "fill": "completion",
    "blank": "completion",
    "填空题": "completion",
    "填空": "completion",
    "unknown": "unknown",
}


def normalize_question_type(raw_type: Any) -> str:
    """Normalize OCS / Chinese question type strings to standard keys."""
    if raw_type is None:
        return "unknown"
    text = clean_sentinel(raw_type).strip().lower()
    if not text or text == "${type}":
        return "unknown"
    if text in _TYPE_MAP:
        return _TYPE_MAP[text]
    for k, v in _TYPE_MAP.items():
        if k in text:
            return v
    return "unknown"


def normalize_options_text(raw_options: Any) -> str:
    """Normalize options input (str, list, None, sentinel) into newline-joined string."""
    if raw_options is None:
        return ""
    if isinstance(raw_options, (list, tuple)):
        lines = [clean_sentinel(item).strip() for item in raw_options]
        return "\n".join(line for line in lines if line)
    return clean_sentinel(raw_options).strip()


def build_ocs_wrapper_config(config: AppConfig) -> list[dict[str, Any]]:
    """Generate OCS 5.0 AnswererWrapper JSON with full imageOptimize support."""
    base_url = f"http://127.0.0.1:{config.port}"
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if config.api_token:
        headers["Authorization"] = f"Bearer {config.api_token}"

    return [
        {
            "name": "百炼图文AI题库",
            "homepage": base_url,
            "url": f"{base_url}/api/query",
            "method": "post",
            "type": "GM_xmlhttpRequest",
            "contentType": "json",
            "responseType": "json",
            "headers": headers,
            "data": {
                "title": "${title}",
                "options": "${options}",
                "type": "${type}",
                "course_name": {
                    "handler": "return (env) => { const e = env || {}; const c = e.courseName || e.course_name || e.course?.name || e.course?.title || e.courseTitle || e.course_title || e.pageTitle || e.page_title || ''; return String(c || '').trim(); }"
                },
                "suggestion_title": "${suggestion_title}",
                "suggestion_options": "${suggestion_options}",
                "images": {
                    "handler": "return (env) => Array.isArray(env.images) ? env.images : []"
                },
            },
            "handler": (
                "return (res) => res && res.code === 1 && res.answer "
                "? [res.question || '', res.answer] : undefined"
            ),
        }
    ]
