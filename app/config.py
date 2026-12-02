"""Persistent application configuration management."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field


BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = BASE_DIR / "data"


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
    vision_model: str = Field(default="qwen-vl-max")
    text_model: str = Field(default="qwen-plus")
    use_vision_for_all: bool = Field(default=False)

    temperature: float = Field(default=0.1, ge=0.0, le=2.0)
    max_tokens: int = Field(default=1024, ge=64, le=8192)
    timeout_seconds: float = Field(default=45.0, ge=5.0, le=300.0)
    max_concurrency: int = Field(default=3, ge=1, le=20)
    enable_cache: bool = Field(default=True)

    white_bg_for_transparent: bool = Field(default=True)
    min_image_dimension: int = Field(default=28, ge=14, le=512)
    max_image_dimension: int = Field(default=1536, ge=256, le=4096)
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
                cfg = AppConfig.model_validate(raw)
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
