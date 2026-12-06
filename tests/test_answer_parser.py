"""Tests for prompt building and OCS-compatible answer normalization."""

from __future__ import annotations

from app.answer_parser import (
    build_prompts,
    count_completion_blanks,
    parse_and_normalize_answer,
    parse_option_lines,
)


def test_parse_option_lines():
    opts = "A. 第一项\nB、第二项\nC: [图片2]\nD 第四项"
    parsed = parse_option_lines(opts)
    assert parsed == [
        ("A", "第一项"),
        ("B", "第二项"),
        ("C", "[图片2]"),
        ("D", "第四项"),
    ]


def test_single_letter_maps_to_option_preserving_image_placeholder():
    opts = "A. [图片1]\nB. [图片2]\nC. [图片3]"
    raw = '{"answer": "B", "analysis": "第二张图正确"}'
    ans, analysis = parse_and_normalize_answer(raw, "single", opts)
    assert ans == "[图片2]"
    assert analysis == "第二张图正确"


def test_multiple_letters_map_and_join_with_hash():
    opts = "A. 面向对象\nB. 过程式\nC. 跨平台\nD. [图片2]"
    raw = '```json\n{"answer": "A, D", "analysis": "选AD"}\n```'
    ans, analysis = parse_and_normalize_answer(raw, "multiple", opts)
    assert ans == "面向对象#[图片2]"
    assert analysis == "选AD"


def test_judgement_normalization():
    assert parse_and_normalize_answer('{"answer": "对"}', "judgement", "")[0] == "正确"
    assert parse_and_normalize_answer('{"answer": "True"}', "judgement", "")[0] == "正确"
    assert parse_and_normalize_answer('{"answer": "×"}', "judgement", "")[0] == "错误"
    assert parse_and_normalize_answer('{"answer": "false"}', "judgement", "")[0] == "错误"


def test_completion_and_plain_text_fallback():
    ans, _ = parse_and_normalize_answer("答案：第一空\n第二空", "completion", "")
    assert ans == "第一空#第二空"

    sys_p, usr_p = build_prompts("single", "题干 [图片1]", "A. x\nB. y", image_count=1)
    assert "[图片1]" in sys_p
    assert "附带图片共 1 张" in usr_p


def test_completion_blank_counting_and_prefix_stripping():
    q3 = "已知蒸汽的温度为200℃，2MPa，定压加热到500℃，则初始时蒸汽处于（ ）状态，终了时刻处于（ ）状态，这一过程所加入的热量为（ ）kJ/kg。"
    assert count_completion_blanks(q3) == 3

    q5 = "分压力为（ ）Pa，含湿量为（ ）g/kg，焓为（ ）kJ/kg，干空气的质量为（ ）kg，湿空气的质量为（ ）kg。"
    assert count_completion_blanks(q5) == 5

    _, usr_p = build_prompts("completion", q5, "", image_count=0)
    assert "本题共有 5 个空" in usr_p
    assert "共 4 个 #" in usr_p

    cleaned, _ = parse_and_normalize_answer(
        '{"answer": "第1空：未饱和水#第2空：过热蒸汽#第3空：2615.20"}',
        "completion",
        "",
    )
    assert cleaned == "未饱和水#过热蒸汽#2615.20"
