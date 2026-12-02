"""Tests for automatic Bailian latest-model discovery, ranking, and disk caching."""

from __future__ import annotations

from pathlib import Path

from app.model_registry import (
    ModelRegistry,
    extract_and_rank_models,
    parse_model_version,
    select_recommended_models,
)


def test_parse_future_qwen_versions():
    assert parse_model_version("qwen5-max") == (5, 0)
    assert parse_model_version("qwen4.5-plus") == (4, 5)
    assert parse_model_version("qwen4-max") == (4, 0)
    assert parse_model_version("qwen3.8-flash") == (3, 8)
    assert parse_model_version("qwen3.7-plus") == (3, 7)
    assert parse_model_version("qwen3-vl-plus") == (3, 0)
    assert parse_model_version("qwen2.5-vl-72b-instruct") == (2, 5)
    assert parse_model_version("qwen-vl-max") == (2, 0)


def test_extract_filters_non_chat_and_prefers_stable_over_snapshot():
    bailian_payload = {
        "success": True,
        "output": {
            "models": [
                {
                    "model": "qwen-image-3.0-pro",
                    "provider": "qwen",
                    "capabilities": ["IG"],
                    "inference_metadata": {"request_modality": ["Text"], "response_modality": ["Image"]},
                },
                {
                    "model": "qwen-audio-3.1-asr-flash-streaming",
                    "provider": "qwen",
                    "capabilities": ["ASR"],
                },
                {
                    "model": "qwen3.8-livetranslate-flash-realtime",
                    "provider": "qwen",
                },
                {
                    "model": "qwen3.5-ocr",
                    "provider": "qwen",
                    "inference_metadata": {"request_modality": ["Text", "Image"], "response_modality": ["Text"]},
                },
                {
                    "model": "qwen4.5-plus-2026-11-01",
                    "provider": "qwen",
                    "inference_metadata": {"request_modality": ["Text", "Image"], "response_modality": ["Text"]},
                },
                {
                    "model": "qwen4.5-plus",
                    "provider": "qwen",
                    "inference_metadata": {"request_modality": ["Text", "Image"], "response_modality": ["Text"]},
                    "model_info": {"context_length": 1000000},
                },
                {
                    "model": "qwen4.5-flash",
                    "provider": "qwen",
                    "inference_metadata": {"request_modality": ["Text", "Image"], "response_modality": ["Text"]},
                },
                {
                    "model": "qwen5-max",
                    "provider": "qwen",
                    "inference_metadata": {"request_modality": ["Text", "Image"], "response_modality": ["Text"]},
                },
            ]
        },
    }

    models = extract_and_rank_models(bailian_payload)
    by_id = {m["id"]: m for m in models}
    assert by_id["qwen-image-3.0-pro"]["is_chat_model"] is False
    assert by_id["qwen-audio-3.1-asr-flash-streaming"]["is_chat_model"] is False
    assert by_id["qwen3.8-livetranslate-flash-realtime"]["is_chat_model"] is False
    assert by_id["qwen3.5-ocr"]["is_specialized"] is True
    assert by_id["qwen4.5-plus-2026-11-01"]["is_snapshot"] is True
    assert by_id["qwen5-max"]["supports_vision"] is True

    # Strategy recommendations must automatically adopt future qwen5 / qwen4.5 versions
    rec_balanced = select_recommended_models(models, "balanced")
    assert rec_balanced["vision_model"] == "qwen5-max"  # highest version overall (5.0 > 4.5)
    assert rec_balanced["text_model"] == "qwen5-max"

    # When same major/minor version has max/plus/flash, balanced picks plus for vision and flash for text
    same_gen_payload = {
        "data": [
            {"id": "qwen4.5-max", "owned_by": "aliyun"},
            {"id": "qwen4.5-plus", "owned_by": "aliyun"},
            {"id": "qwen4.5-flash", "owned_by": "aliyun"},
            {"id": "qwen4.5-plus-2026-11-01", "owned_by": "aliyun"},
        ]
    }
    same_gen = extract_and_rank_models(same_gen_payload)
    assert select_recommended_models(same_gen, "balanced") == {
        "strategy": "balanced",
        "vision_model": "qwen4.5-plus",
        "text_model": "qwen4.5-flash",
    }
    assert select_recommended_models(same_gen, "quality") == {
        "strategy": "quality",
        "vision_model": "qwen4.5-max",
        "text_model": "qwen4.5-max",
    }
    assert select_recommended_models(same_gen, "speed") == {
        "strategy": "speed",
        "vision_model": "qwen4.5-flash",
        "text_model": "qwen4.5-flash",
    }


def test_model_registry_disk_persistence(tmp_path: Path):
    cache_file = tmp_path / "models_cache.json"
    reg = ModelRegistry(cache_path=cache_file)
    snap = reg.get_snapshot("balanced")
    assert snap["source"] == "builtin"
    assert snap["count"] >= 6
    assert reg.is_stale(12) is True
