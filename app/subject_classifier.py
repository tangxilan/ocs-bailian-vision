"""Course-name classification and course-based auto-save policy."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .config import AppConfig

# Courses are user-managed. Broad discipline buckets merged unrelated courses.
BUILTIN_SUBJECTS: list[str] = []
LEGACY_DISCIPLINE_BUCKETS = {
    "高等数学", "线性代数", "概率论与数理统计", "大学物理", "大学英语",
    "计算机基础与编程", "数据结构与算法", "操作系统与计网",
    "马克思主义基本原理", "毛概与习概", "中国近现代史纲要",
    "思想道德与法治", "形势与政策", "化学与材料", "生物与医学",
    "经济与管理", "电路与电子技术", "工程力学与机械",
}
UNCONFIRMED_COURSE = "待确认"


def clean_course_name(value: str) -> str:
    return re.sub(r"[\s\[\]【】()（）\"'“”]+", " ", str(value or "")).strip()


def get_all_candidate_subjects(custom_subjects: list[str] | None = None) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in custom_subjects or []:
        name = clean_course_name(item)
        if name and name not in seen:
            seen.add(name)
            result.append(name)
    return result


def normalize_subject(raw_subject: str, candidates: list[str]) -> str:
    """Match an AI guess to a configured course without fuzzy discipline guessing."""
    name = clean_course_name(raw_subject)
    if not name or name in LEGACY_DISCIPLINE_BUCKETS:
        return ""
    for course in candidates:
        if clean_course_name(course).casefold() == name.casefold():
            return course
    return name if 2 <= len(name) <= 40 else ""


def infer_subject_from_text(
    title: str, options: str = "", candidates: list[str] | None = None
) -> str:
    """Infer only when a configured course name is explicitly present."""
    text = f"{title}\n{options}".casefold()
    for course in candidates or []:
        if clean_course_name(course).casefold() in text:
            return course
    return ""


def resolve_question_subject(
    ai_subject: str,
    title: str,
    options: str = "",
    custom_subjects: list[str] | None = None,
    course_name: str = "",
) -> str:
    """Prefer explicit OCS course metadata, then AI, otherwise require confirmation."""
    candidates = get_all_candidate_subjects(custom_subjects)
    page_course = clean_course_name(course_name)
    if page_course:
        return normalize_subject(page_course, candidates) or page_course
    model_course = normalize_subject(ai_subject, candidates)
    if model_course:
        return model_course
    return infer_subject_from_text(title, options, candidates) or UNCONFIRMED_COURSE


def evaluate_auto_save(subject: str, config: "AppConfig") -> tuple[bool, str]:
    """Decide whether a question should be auto-saved into its course group."""
    if not getattr(config, "auto_save_enabled", False):
        return (False, "")
    course = clean_course_name(subject) or UNCONFIRMED_COURSE
    if getattr(config, "auto_save_all_subjects", False):
        return (True, course)
    checked = {
        clean_course_name(item).casefold()
        for item in (getattr(config, "auto_save_subjects", None) or [])
        if clean_course_name(item)
    }
    return (course.casefold() in checked, course)
