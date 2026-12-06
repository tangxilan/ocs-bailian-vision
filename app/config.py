"""Persistent application configuration management."""

from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field


def _is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


RESOURCE_DIR = (
    Path(sys._MEIPASS)
    if _is_frozen() and hasattr(sys, "_MEIPASS")
    else Path(__file__).resolve().parent.parent
)
RUNTIME_DIR = (
    Path(sys.executable).resolve().parent
    if _is_frozen()
    else Path(__file__).resolve().parent.parent
)
BASE_DIR = RESOURCE_DIR


def resolve_default_data_dir(
    runtime_dir: Path | None = None,
    local_app_data: str | None = None,
) -> Path:
    """Prefer portable ./data next to executable; fall back to LocalAppData if unwritable."""
    base = runtime_dir if runtime_dir is not None else RUNTIME_DIR
    portable_dir = base / "data"
    try:
        portable_dir.mkdir(parents=True, exist_ok=True)
        probe = portable_dir / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return portable_dir
    except OSError:
        app_data = (
            local_app_data
            if local_app_data is not None
            else (os.environ.get("LOCALAPPDATA") or str(Path.home()))
        )
        fallback = Path(app_data) / "OCS-Bailian-Vision" / "data"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


DEFAULT_DATA_DIR = resolve_default_data_dir()


def mask_secret(secret: str) -> str:
    """Return a masked representation of an API key or secret token."""
    if not secret:
        return ""
    if len(secret) <= 8:
        return "*" * len(secret)
    return f"{secret[:3]}****{secret[-4:]}"


def is_masked_value(value: str) -> bool:
    """Check whether a submitted string appears to be a masked placeholder."""
    return "****" in value


class AppConfig(BaseModel):
    """Runtime and Bailian API configuration."""

    host: str = Field(default="127.0.0.1")
    port: int = Field(default=8765, ge=1, le=65535)
    api_token: str = Field(default="")

    bailian_api_key: str = Field(default="")
    bailian_base_url: str = Field(
        default="https://dashscope.aliyuncs.com/compatible-mode/v1"
    )
    vision_model: str = Field(default="qwen3.7-plus")
    text_model: str = Field(default="qwen3.8-flash")
    use_vision_for_all: bool = Field(default=False)

    auto_fetch_models: bool = Field(default=True)
    auto_select_latest_models: bool = Field(default=True)
    auto_model_strategy: str = Field(default="balanced")
    auto_fetch_interval_hours: int = Field(default=12, ge=1, le=168)

    auto_save_enabled: bool = Field(default=False)
    auto_save_all_subjects: bool = Field(default=False)
    auto_save_subjects: list[str] = Field(default_factory=list)
    custom_subjects: list[str] = Field(default_factory=list)

    temperature: float = Field(default=0.1, ge=0.0, le=2.0)
    max_tokens: int = Field(default=4096, ge=256, le=16384)
    enable_thinking: bool = Field(default=True)
    thinking_budget: int = Field(default=2048, ge=256, le=16384)
    timeout_seconds: float = Field(default=55.0, ge=5.0, le=300.0)
    max_concurrency: int = Field(default=3, ge=1, le=20)
    enable_cache: bool = Field(default=True)

    white_bg_for_transparent: bool = Field(default=True)
    min_image_dimension: int = Field(default=28, ge=14, le=512)
    max_image_dimension: int = Field(default=2048, ge=256, le=4096)
    auto_download_image_urls: bool = Field(default=True)

    custom_system_prompt: str = Field(default="")


class ConfigManager:
    """Thread-safe JSON-backed configuration manager."""

    def __init__(self, config_path: Path | None = None) -> None:
        self.config_path = config_path or (DEFAULT_DATA_DIR / "config.json")
        self._lock = threading.RLock()
        self._config = self._load_or_init()

    def _load_or_init(self) -> AppConfig:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        if self.config_path.exists():
            try:
                raw = json.loads(self.config_path.read_text(encoding="utf-8"))
                upgraded = False
                if isinstance(raw, dict) and "enable_thinking" not in raw:
                    if raw.get("max_tokens") == 1024:
                        raw["max_tokens"] = 4096
                        upgraded = True
                    if raw.get("max_image_dimension") == 1536:
                        raw["max_image_dimension"] = 2048
                        upgraded = True
                    if raw.get("timeout_seconds") == 45.0:
                        raw["timeout_seconds"] = 55.0
                        upgraded = True
                cfg = AppConfig.model_validate(raw)
                if upgraded:
                    self._save(cfg)
                return cfg
            except Exception:
                # Fall back to defaults if file is corrupted, keeping backup.
                backup = self.config_path.with_suffix(".json.bak")
                try:
                    self.config_path.replace(backup)
                except OSError:
                    pass
        cfg = AppConfig()
        env_key = os.getenv("DASHSCOPE_API_KEY", "").strip()
        if env_key:
            cfg.bailian_api_key = env_key
        self._save(cfg)
        return cfg

    def _save(self, cfg: AppConfig) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(
            json.dumps(cfg.model_dump(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def get(self) -> AppConfig:
        with self._lock:
            return self._config.model_copy(deep=True)

    def get_public_dict(self) -> dict[str, Any]:
        """Return config dict with masked secrets safe for UI display."""
        with self._lock:
            data = self._config.model_dump()
            raw_key = data.get("bailian_api_key", "")
            data["has_bailian_api_key"] = bool(raw_key)
            data["bailian_api_key"] = mask_secret(raw_key)
            return data

    def update(self, patch: dict[str, Any]) -> AppConfig:
        """Apply partial updates while preserving secret key if masked/omitted."""
        with self._lock:
            current = self._config.model_dump()
            clear_key = bool(patch.pop("clear_bailian_api_key", False))

            for key, value in patch.items():
                if key not in current:
                    continue
                if key == "bailian_api_key":
                    val_str = (value or "").strip()
                    if clear_key:
                        current[key] = ""
                    elif val_str and not is_masked_value(val_str):
                        current[key] = val_str
                    # Empty or masked input preserves the existing stored key.
                    continue
                if key == "bailian_base_url" and isinstance(value, str):
                    current[key] = value.strip().rstrip("/")
                    continue
                if isinstance(value, str) and key in {
                    "host",
                    "api_token",
                    "vision_model",
                    "text_model",
                }:
                    current[key] = value.strip()
                    continue
                current[key] = value

            updated = AppConfig.model_validate(current)
            self._save(updated)
            self._config = updated
            return updated.model_copy(deep=True)
