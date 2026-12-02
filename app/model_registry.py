"""Automatic Bailian latest-model discovery, ranking, strategy selection, and disk cache."""

from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from .config import AppConfig, DEFAULT_DATA_DIR

if TYPE_CHECKING:
    from .bailian_client import BailianClient


_DATED_SNAPSHOT_RE = re.compile(r"(?:-20\d{2}-\d{2}-\d{2}|-20\d{6}|-v?\d{8})$", re.IGNORECASE)
_QWEN_VER_RE = re.compile(r"^qwen(\d+(?:\.\d+)?)(?:-|$)", re.IGNORECASE)

_NON_CHAT_KEYWORDS = (
    "-image",
    "wan",
    "flux",
    "-video",
    "t2v",
    "i2v",
    "-asr",
    "-tts",
    "-audio",
    "cosyvoice",
    "paraformer",
    "embedding",
    "rerank",
    "-realtime",
    "livetranslate",
    "mt-",
    "math-",
    "coder-",
)

_SPECIALIZED_VISION_ONLY = ("-ocr", "gui-")

_VISION_KEYWORDS = (
    "qwen4",
    "qwen3.8",
    "qwen3.7",
    "qwen3.5",
    "-vl",
    "vl-",
    "omni",
    "ocr",
    "qvq",
    "gui",
)

FALLBACK_MODELS: list[dict[str, Any]] = [
    {
        "id": "qwen4-max",
        "name": "Qwen4-Max",
        "owned_by": "qwen",
        "supports_vision": True,
        "vision_hint": True,
        "is_chat_model": True,
        "is_snapshot": False,
        "is_specialized": False,
        "version": [4, 0],
        "published_time": "",
        "context_length": 1000000,
    },
    {
        "id": "qwen3.7-plus",
        "name": "Qwen3.7-Plus",
        "owned_by": "qwen",
        "supports_vision": True,
        "vision_hint": True,
        "is_chat_model": True,
        "is_snapshot": False,
        "is_specialized": False,
        "version": [3, 7],
        "published_time": "",
        "context_length": 1000000,
    },
    {
        "id": "qwen3.8-flash",
        "name": "Qwen3.8-Flash",
        "owned_by": "qwen",
        "supports_vision": True,
        "vision_hint": True,
        "is_chat_model": True,
        "is_snapshot": False,
        "is_specialized": False,
        "version": [3, 8],
        "published_time": "",
        "context_length": 1000000,
    },
    {
        "id": "qwen3.5-plus",
        "name": "Qwen3.5-Plus",
        "owned_by": "qwen",
        "supports_vision": True,
        "vision_hint": True,
        "is_chat_model": True,
        "is_snapshot": False,
        "is_specialized": False,
        "version": [3, 5],
        "published_time": "",
        "context_length": 1000000,
    },
    {
        "id": "qwen3-vl-plus",
        "name": "Qwen3-VL-Plus",
        "owned_by": "qwen",
        "supports_vision": True,
        "vision_hint": True,
        "is_chat_model": True,
        "is_snapshot": False,
        "is_specialized": False,
        "version": [3, 0],
        "published_time": "",
        "context_length": 256000,
    },
    {
        "id": "qwen-vl-max",
        "name": "Qwen-VL-Max",
        "owned_by": "qwen",
        "supports_vision": True,
        "vision_hint": True,
        "is_chat_model": True,
        "is_snapshot": False,
        "is_specialized": False,
        "version": [2, 0],
        "published_time": "",
        "context_length": 32768,
    },
    {
        "id": "qwen-plus",
        "name": "Qwen-Plus",
        "owned_by": "qwen",
        "supports_vision": False,
        "vision_hint": False,
        "is_chat_model": True,
        "is_snapshot": False,
        "is_specialized": False,
        "version": [2, 0],
        "published_time": "",
        "context_length": 131072,
    },
    {
        "id": "deepseek-v3",
        "name": "DeepSeek-V3",
        "owned_by": "deepseek",
        "supports_vision": False,
        "vision_hint": False,
        "is_chat_model": True,
        "is_snapshot": False,
        "is_specialized": False,
        "version": [0, 0],
        "published_time": "",
        "context_length": 65536,
    },
]


def parse_model_version(model_id: str) -> tuple[int, int]:
    """Parse major/minor version from Qwen model IDs such as qwen5-max or qwen3.8-flash."""
    low = model_id.strip().lower()
    m = _QWEN_VER_RE.match(low)
    if m:
        parts = m.group(1).split(".")
        major = int(parts[0])
        minor = int(parts[1]) if len(parts) > 1 else 0
        return (major, minor)
    if low.startswith("qwen-"):
        return (2, 0)
    return (0, 0)


def _is_non_chat_id(model_id: str) -> bool:
    low = model_id.lower()
    return any(kw in low for kw in _NON_CHAT_KEYWORDS)


def _is_specialized_id(model_id: str) -> bool:
    low = model_id.lower()
    return any(kw in low for kw in _SPECIALIZED_VISION_ONLY)


def _is_snapshot_id(model_id: str) -> bool:
    return bool(_DATED_SNAPSHOT_RE.search(model_id.strip()))


def _model_tier(model_id: str) -> str:
    low = model_id.lower()
    if "max" in low:
        return "max"
    if "plus" in low:
        return "plus"
    if "flash" in low:
        return "flash"
    if "turbo" in low:
        return "turbo"
    return "other"


def _normalize_model_entry(entry: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(entry, dict):
        return None
    mid = str(entry.get("id") or entry.get("model") or "").strip()
    if not mid:
        return None

    low = mid.lower()
    owned_by = str(
        entry.get("owned_by") or entry.get("provider") or ("qwen" if low.startswith("qwen") else "aliyun")
    ).strip()
    name = str(entry.get("name") or mid).strip()

    meta = entry.get("inference_metadata") or {}
    req_mod = [str(m).lower() for m in (meta.get("request_modality") or [])]
    resp_mod = [str(m).lower() for m in (meta.get("response_modality") or [])]
    caps = [str(c).lower() for c in (entry.get("capabilities") or [])]

    # Vision capability check: prefer authoritative Bailian metadata when present
    if req_mod or caps:
        supports_vision = ("image" in req_mod) or ("vu" in caps) or any(
            kw in low for kw in _VISION_KEYWORDS
        )
    else:
        supports_vision = any(kw in low for kw in _VISION_KEYWORDS)

    # Chat QA suitability check
    is_non_chat = _is_non_chat_id(mid)
    if resp_mod and "text" not in resp_mod:
        is_non_chat = True
    if any(c in ("ig", "vg", "asr", "tts") for c in caps) and "text-generation" not in caps and "vu" not in caps:
        is_non_chat = True

    is_chat_model = not is_non_chat
    is_snapshot = _is_snapshot_id(mid)
    is_specialized = _is_specialized_id(mid)
    ver = parse_model_version(mid)
    model_info = entry.get("model_info") or {}
    ctx_len = model_info.get("context_length")

    return {
        "id": mid,
        "name": name,
        "owned_by": owned_by,
        "supports_vision": supports_vision,
        "vision_hint": supports_vision,
        "is_chat_model": is_chat_model,
        "is_snapshot": is_snapshot,
        "is_specialized": is_specialized,
        "version": [ver[0], ver[1]],
        "published_time": str(entry.get("published_time") or ""),
        "context_length": int(ctx_len) if isinstance(ctx_len, int) else None,
    }


def _display_sort_key(item: dict[str, Any]) -> tuple[Any, ...]:
    ver = tuple(item.get("version") or [0, 0])
    tier = _model_tier(item["id"])
    tier_rank = {"plus": 0, "max": 1, "flash": 2, "turbo": 3, "other": 4}.get(tier, 4)
    return (
        0 if item.get("is_chat_model") else 1,
        0 if not item.get("is_specialized") else 1,
        0 if not item.get("is_snapshot") else 1,
        0 if str(item.get("owned_by", "")).lower().startswith("qwen") or item["id"].lower().startswith("qwen") else 1,
        -ver[0],
        -ver[1],
        tier_rank,
        item["id"].lower(),
    )


def extract_and_rank_models(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Parse either Bailian /api/v1/models or OpenAI /models JSON into ranked model entries."""
    raw_items: list[Any] = []
    if isinstance(payload.get("output"), dict) and isinstance(payload["output"].get("models"), list):
        raw_items = payload["output"]["models"]
    elif isinstance(payload.get("data"), list):
        raw_items = payload["data"]
    elif isinstance(payload.get("models"), list):
        raw_items = payload["models"]

    by_id: dict[str, dict[str, Any]] = {}
    for raw in raw_items:
        norm = _normalize_model_entry(raw)
        if not norm:
            continue
        existing = by_id.get(norm["id"])
        # Prefer richer entry (e.g. from /api/v1/models with context_length / published_time)
        if existing is None or (norm.get("context_length") and not existing.get("context_length")):
            by_id[norm["id"]] = norm

    models = list(by_id.values())
    models.sort(key=_display_sort_key)
    return models


def _pick_best_candidate(
    candidates: list[dict[str, Any]],
    tier_order: tuple[str, ...],
) -> str | None:
    if not candidates:
        return None
    tier_priority = {t: i for i, t in enumerate(tier_order)}

    def _score(m: dict[str, Any]) -> tuple[Any, ...]:
        mid = m["id"]
        low = mid.lower()
        ver = tuple(m.get("version") or [0, 0])
        is_qwen = low.startswith("qwen")
        tier = _model_tier(mid)
        t_rank = tier_priority.get(tier, len(tier_priority) + 1)
        is_omni = "omni" in low
        is_vl = "-vl" in low
        return (
            0 if not m.get("is_snapshot") else 1,
            0 if is_qwen else 1,
            0 if not is_omni else 1,
            -ver[0],
            -ver[1],
            t_rank,
            1 if is_vl else 0,
            low,
        )

    best = min(candidates, key=_score)
    return best["id"]


def select_recommended_models(
    models: list[dict[str, Any]], strategy: str = "balanced"
) -> dict[str, str]:
    """Select the best latest vision_model & text_model for the chosen strategy."""
    eligible_chat = [
        m
        for m in models
        if m.get("is_chat_model", True) and not m.get("is_specialized", False)
    ]
    if not eligible_chat:
        eligible_chat = [m for m in models if not m.get("is_specialized", False)] or list(models)

    eligible_vision = [m for m in eligible_chat if m.get("supports_vision")]
    if not eligible_vision:
        eligible_vision = eligible_chat

    strat = (strategy or "balanced").strip().lower()
    if strat == "quality":
        vision_tiers = ("max", "plus", "flash", "turbo")
        text_tiers = ("max", "plus", "flash", "turbo")
    elif strat == "speed":
        vision_tiers = ("flash", "plus", "turbo", "max")
        text_tiers = ("flash", "turbo", "plus", "max")
    else:
        strat = "balanced"
        vision_tiers = ("plus", "max", "flash", "turbo")
        text_tiers = ("flash", "plus", "turbo", "max")

    vision_pick = _pick_best_candidate(eligible_vision, vision_tiers) or "qwen3.7-plus"
    text_pick = _pick_best_candidate(eligible_chat, text_tiers) or "qwen3.8-flash"
    return {
        "strategy": strat,
        "vision_model": vision_pick,
        "text_model": text_pick,
    }


def build_presets(models: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    """Build top 6 vision and top 6 text model presets for UI quick-pick chips."""
    eligible = [
        m
        for m in models
        if m.get("is_chat_model", True)
        and not m.get("is_specialized", False)
        and not m.get("is_snapshot", False)
    ]
    if not eligible:
        eligible = [m for m in models if m.get("is_chat_model", True)]

    vision_ids = [m["id"] for m in eligible if m.get("supports_vision")][:6]
    text_ids = [m["id"] for m in eligible][:6]

    if not vision_ids:
        vision_ids = [m["id"] for m in FALLBACK_MODELS if m.get("supports_vision")][:6]
    if not text_ids:
        text_ids = [m["id"] for m in FALLBACK_MODELS][:6]
    return vision_ids, text_ids


class ModelRegistry:
    """Thread-safe persistent cache & live sync coordinator for Bailian models."""

    def __init__(self, cache_path: Path | None = None) -> None:
        self.cache_path = cache_path or (DEFAULT_DATA_DIR / "models_cache.json")
        self._lock = threading.RLock()
        self._state = self._load_or_default()

    def _load_or_default(self) -> dict[str, Any]:
        if self.cache_path.exists():
            try:
                raw = json.loads(self.cache_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and isinstance(raw.get("models"), list) and raw["models"]:
                    return raw
            except Exception:
                pass
        return self._build_state(FALLBACK_MODELS, source="builtin", fetched_at="", base_url="")

    @staticmethod
    def _build_state(
        models: list[dict[str, Any]],
        *,
        source: str,
        fetched_at: str,
        base_url: str,
    ) -> dict[str, Any]:
        vision_presets, text_presets = build_presets(models)
        recommendations = {
            strat: select_recommended_models(models, strat)
            for strat in ("balanced", "quality", "speed")
        }
        return {
            "fetched_at": fetched_at,
            "source": source,
            "base_url": base_url,
            "models": models,
            "recommendations": recommendations,
            "vision_presets": vision_presets,
            "text_presets": text_presets,
        }

    def _save(self, state: dict[str, Any]) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(
            json.dumps(state, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def get_snapshot(self, strategy: str = "balanced") -> dict[str, Any]:
        with self._lock:
            strat = strategy if strategy in ("balanced", "quality", "speed") else "balanced"
            recs = self._state.get("recommendations") or {}
            active_rec = recs.get(strat) or select_recommended_models(
                self._state.get("models") or FALLBACK_MODELS, strat
            )
            models = list(self._state.get("models") or [])
            return {
                "fetched_at": self._state.get("fetched_at") or "",
                "source": self._state.get("source") or "builtin",
                "base_url": self._state.get("base_url") or "",
                "count": len(models),
                "strategy": strat,
                "recommended": active_rec,
                "recommendations": recs,
                "vision_presets": list(self._state.get("vision_presets") or []),
                "text_presets": list(self._state.get("text_presets") or []),
                "models": models,
            }

    def is_stale(self, interval_hours: int = 12, base_url: str = "") -> bool:
        with self._lock:
            fetched_at = self._state.get("fetched_at") or ""
            if not fetched_at or self._state.get("source") == "builtin":
                return True
            if base_url and self._state.get("base_url") and self._state.get("base_url") != base_url.rstrip("/"):
                return True
            try:
                dt = datetime.fromisoformat(fetched_at)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                age_hours = (datetime.now(timezone.utc) - dt.astimezone(timezone.utc)).total_seconds() / 3600.0
                return age_hours >= max(1, interval_hours)
            except Exception:
                return True

    async def sync(
        self,
        config: AppConfig,
        bailian_client: BailianClient,
        force: bool = True,
    ) -> dict[str, Any]:
        """Fetch latest models from Bailian API, rank them, and persist cache."""
        if not config.bailian_api_key:
            raise ValueError("未配置阿里云百炼 API Key，请先填写 API Key。")

        base_url = (
            config.bailian_base_url
            or "https://dashscope.aliyuncs.com/compatible-mode/v1"
        ).rstrip("/")

        if not force and not self.is_stale(config.auto_fetch_interval_hours, base_url=base_url):
            return self.get_snapshot(config.auto_model_strategy)

        parsed = urlparse(base_url)
        origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else ""

        candidates: list[tuple[str, str]] = []
        if origin:
            candidates.append((f"{origin}/api/v1/models?providers=qwen&page_size=100", "bailian_api"))
        candidates.append((f"{base_url}/models", "openai_compatible"))

        merged: list[dict[str, Any]] = []
        used_source = ""
        last_err: Exception | None = None

        for url, source_name in candidates:
            try:
                payload = await bailian_client._fetch_models_json(config, url)
                extracted = extract_and_rank_models(payload)
                if extracted:
                    merged = extracted
                    used_source = source_name
                    break
            except Exception as exc:
                last_err = exc

        if not merged:
            if last_err:
                raise RuntimeError(str(last_err))
            raise RuntimeError("未能从百炼接口获取到可用模型列表，请检查 Base URL 与 API Key 地域是否匹配。")

        now_str = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
        new_state = self._build_state(
            merged,
            source=used_source,
            fetched_at=now_str,
            base_url=base_url,
        )
        with self._lock:
            self._state = new_state
            self._save(new_state)

        return self.get_snapshot(config.auto_model_strategy)
