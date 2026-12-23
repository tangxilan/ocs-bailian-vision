"""Prompt construction and OCS-compatible answer normalization."""

from __future__ import annotations

import json
import re

_OPTION_PREFIX_RE = re.compile(r"^\s*([A-Ha-h])\s*[\.、．:：\)\]]\s*(.+)$")
_OPTION_SPACE_RE = re.compile(r"^\s*([A-Ha-h])\s+([^\s].*)$")
_ANSWER_LABEL_RE = re.compile(
    r"^\s*(?:正确答案|参考答案|答案|Answer|answer)\s*[:：]\s*", re.IGNORECASE
)
_BARE_LETTER_RE = re.compile(r"^(?:选项\s*)?([A-Ha-h])(?:\s*[\.、．:：])?$")
_MULTI_LETTERS_RE = re.compile(r"^(?:选项\s*)?([A-Ha-h](?:[\s,，、;#|/&+]*[A-Ha-h])+)$")
_COMPLETION_SLOT_PREFIX_RE = re.compile(
    r"^\s*(?:第\s*\d+\s*空\s*[:：]?|空\s*\d+\s*[:：]?|\(\d+\)\s*[:：]?|（\d+）\s*[:：]?|\d+\s*[、:：\)]\s*)"
)
_BLANK_PATTERN_RE = re.compile(r"[(（]\s*[)）]|_{2,}|＿{2,}")

_JUDGEMENT_TRUE = {
    "对",
    "是",
    "正确",
    "确定",
    "对的",
    "是的",
    "正确的",
    "√",
    "true",
    "t",
    "yes",
    "y",
    "1",
}
_JUDGEMENT_FALSE = {
    "错",
    "非",
    "否",
    "错误",
    "不对",
    "不正确",
    "不正确的",
    "不是",
    "不是的",
    "×",
    "x",
    "false",
    "f",
    "no",
    "n",
    "0",
}

_TYPE_LABEL = {
    "single": "单选题",
    "multiple": "多选题",
    "judgement": "判断题",
    "completion": "填空题",
    "unknown": "未知题型",
}


def parse_option_lines(options: str) -> list[tuple[str, str]]:
    """Parse option lines into (letter_or_empty, option_content) tuples."""
    if not options:
        return []
    parsed: list[tuple[str, str]] = []
    for raw_line in options.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m = _OPTION_PREFIX_RE.match(line)
        if m:
            parsed.append((m.group(1).upper(), m.group(2).strip()))
            continue
        m2 = _OPTION_SPACE_RE.match(line)
        if m2:
            parsed.append((m2.group(1).upper(), m2.group(2).strip()))
            continue
        parsed.append(("", line))
    return parsed


def _get_option_by_letter(
    letter: str, parsed_options: list[tuple[str, str]]
) -> str | None:
    if not parsed_options:
        return None
    target = letter.upper()
    for opt_letter, content in parsed_options:
        if opt_letter == target:
            return content
    idx = ord(target) - ord("A")
    if 0 <= idx < len(parsed_options):
        return parsed_options[idx][1]
    return None


def count_completion_blanks(title: str) -> int:
    """Count empty parentheses or underscore blanks in a completion question stem."""
    if not title:
        return 0
    return len(_BLANK_PATTERN_RE.findall(title))


def build_prompts(
    q_type: str,
    title: str,
    options: str,
    image_count: int,
    custom_system_prompt: str = "",
    subject_candidates: list[str] | None = None,
    course_name: str = "",
) -> tuple[str, str]:
    """Build system and user prompts tailored for OCS 5.0 automatic resolvers."""
    system_parts = [
        "你是一个高精度网课自动答题助手，专门服务于 OCS 网课助手。",
        "必须严格遵守以下答案格式规则，否则脚本无法自动勾选或填写：",
        "1. 输出必须是合法 JSON 对象：{\"answer\": \"...\", \"analysis\": \"一句话简短解析\", \"subject\": \"所属学科\"}，不要输出额外多余前缀。",
        "2. answer 字段必须只包含最精简的最终答案，绝对不能包含思考过程、推理步骤、英文草稿或多余解释！",
        "3. 如果题目或选项中包含 [图片1]、[图片2] 等占位符，它们严格对应附带的编号图片。",
        "4. 单选题 (single)：answer 必须输出正确选项的完整原文内容（不要只写 A/B/C/D，也不要带 'A.' 等选项前缀；若正确选项包含图片占位符如 [图片2]，请原样保留 [图片2]）。",
        "5. 多选题 (multiple)：answer 必须输出所有正确选项的原文内容，严格使用 # 拼接（例如：选项1#选项2；若选项是图片占位符，如 [图片1]#[图片3]）。",
        "6. 判断题 (judgement)：answer 只能输出 正确 或 错误。",
        "7. 填空题 (completion)：answer 按空顺序给出答案文本，多个空之间严格使用 # 拼接（例如：答案1#答案2）。",
        "8. 未知题型 (unknown)：如果有选项，请输出正确选项的原文（多选则用 # 拼接）；无选项则给出简明最终答案。",
    ]
    if subject_candidates:
        system_parts.append(
            "9. subject 字段必须填写具体课程名称，不要填写宽泛学科门类；优先从用户维护的课程列表中选择，无法匹配时填写实际课程名："
            + "、".join(subject_candidates)
        )
    if custom_system_prompt.strip():
        system_parts.append("用户补充要求：\n" + custom_system_prompt.strip())

    if course_name.strip():
        system_parts.append("10. OCS 当前页面提供的课程名称/上下文为：" + course_name.strip() + "。若明确是课程名，subject 必须优先使用该名称。")

    type_cn = _TYPE_LABEL.get(q_type, "未知题型")
    user_lines = [
        f"当前课程上下文：{course_name.strip() or '未提供，请识别具体课程；不确定时填写待确认'}",
        f"题型：{type_cn} ({q_type})",
        f"题目：{title}",
    ]
    if options:
        user_lines.append(f"选项：\n{options}")
    if q_type == "completion":
        blank_count = count_completion_blanks(title)
        if blank_count >= 1:
            user_lines.append(
                f"注意：本题共有 {blank_count} 个空，answer 必须严格包含 {blank_count} 个答案并用 # 分隔（共 {max(0, blank_count - 1)} 个 #）；"
                "若题干括号后已给出单位（如 Pa、kJ/kg、kg），答案中不要重复写单位；严格遵守题干要求的小数位数/有效数字。"
            )
    if image_count > 0:
        user_lines.append(
            f"附带图片共 {image_count} 张，已按 [图片1] 到 [图片{image_count}] 的顺序依次提供。"
        )
    user_lines.append('请直接返回 JSON：{"answer": "...", "analysis": "...", "subject": "..."}')

    return "\n".join(system_parts), "\n\n".join(user_lines)


def extract_subject_from_raw(raw_text: str) -> str:
    """Extract the 'subject' field from JSON or fenced JSON model output."""
    text = (raw_text or "").strip()
    if not text:
        return ""
    candidates = [text]
    candidates.extend(re.findall(r"```(?:json)?\s*([\s\S]*?)```", text, re.IGNORECASE))
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])

    for cand in candidates:
        try:
            obj = json.loads(cand.strip())
            if isinstance(obj, dict) and obj.get("subject"):
                return str(obj["subject"]).strip()
        except Exception:
            continue
    return ""


def _extract_json_payload(raw_text: str) -> tuple[str, str]:
    """Extract (answer, analysis) from JSON or fenced JSON, falling back to plain text."""
    text = raw_text.strip()
    if not text:
        return "", ""

    candidates = [text]
    fenced = re.findall(r"```(?:json)?\s*([\s\S]*?)```", text, re.IGNORECASE)
    candidates.extend(fenced)

    # Also try extracting outermost {...}
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])

    for cand in candidates:
        try:
            obj = json.loads(cand.strip())
            if isinstance(obj, dict) and "answer" in obj:
                ans = obj.get("answer")
                if isinstance(ans, list):
                    ans_str = "#".join(str(x).strip() for x in ans if str(x).strip())
                else:
                    ans_str = str(ans or "").strip()
                analysis = str(obj.get("analysis") or "").strip()
                return ans_str, analysis
        except Exception:
            continue

    # Plain-text fallback
    cleaned = re.sub(r"```[\s\S]*?```", "", text).strip()
    cleaned = _ANSWER_LABEL_RE.sub("", cleaned).strip()
    return cleaned, ""


def _strip_single_option_prefix(ans: str, parsed_options: list[tuple[str, str]]) -> str:
    """If model returned 'A. content' while options exist, strip 'A.' if content matches."""
    if not parsed_options:
        return ans
    m = _OPTION_PREFIX_RE.match(ans)
    if m:
        candidate_content = m.group(2).strip()
        for _, opt_content in parsed_options:
            if opt_content == candidate_content:
                return opt_content
        return candidate_content
    return ans


def parse_and_normalize_answer(
    raw_content: str, q_type: str, options: str
) -> tuple[str, str]:
    """Parse raw model output and normalize answer format for OCS resolvers."""
    ans, analysis = _extract_json_payload(raw_content)
    ans = _ANSWER_LABEL_RE.sub("", ans).strip()
    if not ans:
        return "", analysis

    parsed_options = parse_option_lines(options)

    if q_type == "judgement":
        token = re.sub(r"[\s。.,，!！]+", "", ans).lower()
        if token in _JUDGEMENT_TRUE:
            return "正确", analysis
        if token in _JUDGEMENT_FALSE:
            return "错误", analysis
        if any(w in ans for w in ("正确", "对", "√", "True", "true")) and not any(
            w in ans for w in ("错误", "不正确", "不对", "×", "False", "false")
        ):
            return "正确", analysis
        if any(w in ans for w in ("错误", "不正确", "不对", "错", "×", "False", "false")):
            return "错误", analysis
        return ans, analysis

    if q_type == "single":
        m = _BARE_LETTER_RE.match(ans)
        if m and parsed_options:
            mapped = _get_option_by_letter(m.group(1), parsed_options)
            if mapped:
                return mapped, analysis
        ans = _strip_single_option_prefix(ans, parsed_options)
        return ans, analysis

    if q_type == "multiple":
        m = _MULTI_LETTERS_RE.match(ans)
        if m and parsed_options:
            letters = re.findall(r"[A-Ha-h]", m.group(1))
            mapped_items: list[str] = []
            seen: set[str] = set()
            for letter in letters:
                up = letter.upper()
                if up in seen:
                    continue
                seen.add(up)
                item = _get_option_by_letter(up, parsed_options)
                if item:
                    mapped_items.append(item)
            if mapped_items:
                return "#".join(mapped_items), analysis

        # Normalize common separators into '#'
        ans_norm = ans.replace("---", "#").replace("\r\n", "\n")
        if "#" in ans_norm:
            parts = [p.strip() for p in ans_norm.split("#") if p.strip()]
        elif "\n" in ans_norm:
            parts = [p.strip() for p in ans_norm.split("\n") if p.strip()]
        elif "；" in ans_norm or ";" in ans_norm:
            parts = [p.strip() for p in re.split(r"[;；]", ans_norm) if p.strip()]
        else:
            parts = [ans_norm.strip()]

        cleaned_parts = [_strip_single_option_prefix(p, parsed_options) for p in parts]
        return "#".join(p for p in cleaned_parts if p), analysis

    if q_type == "completion":
        ans_norm = ans.replace("---", "#").replace("\r\n", "\n")
        if "#" in ans_norm:
            raw_parts = [p.strip() for p in ans_norm.split("#") if p.strip()]
        elif "\n" in ans_norm:
            raw_parts = [p.strip() for p in ans_norm.split("\n") if p.strip()]
        else:
            raw_parts = [ans_norm.strip()]
        cleaned_parts = [
            _COMPLETION_SLOT_PREFIX_RE.sub("", p).strip() for p in raw_parts
        ]
        return "#".join(p for p in cleaned_parts if p), analysis

    # unknown type: if options exist and model answered bare letters, resolve them nicely
    if parsed_options:
        m_single = _BARE_LETTER_RE.match(ans)
        if m_single:
            mapped = _get_option_by_letter(m_single.group(1), parsed_options)
            if mapped:
                return mapped, analysis
        m_multi = _MULTI_LETTERS_RE.match(ans)
        if m_multi:
            letters = re.findall(r"[A-Ha-h]", m_multi.group(1))
            mapped_items = []
            for letter in letters:
                item = _get_option_by_letter(letter, parsed_options)
                if item and item not in mapped_items:
                    mapped_items.append(item)
            if mapped_items:
                return "#".join(mapped_items), analysis

    return ans, analysis
