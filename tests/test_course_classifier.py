from types import SimpleNamespace

from app.subject_classifier import (
    UNCONFIRMED_COURSE,
    evaluate_auto_save,
    get_all_candidate_subjects,
    resolve_question_subject,
)


def test_course_list_uses_user_defined_course_names_only():
    assert get_all_candidate_subjects(["数据库原理", "Python 程序设计"]) == [
        "数据库原理",
        "Python 程序设计",
    ]


def test_page_course_metadata_takes_priority_over_question_keywords():
    result = resolve_question_subject(
        "数据结构",
        "求矩阵 A 的特征值",
        custom_subjects=["数据库原理", "线性代数"],
        course_name="数据库原理",
    )
    assert result == "数据库原理"


def test_ai_course_name_is_not_collapsed_into_broad_discipline():
    result = resolve_question_subject(
        "Python 程序设计",
        "下面代码输出什么？",
        custom_subjects=["数据库原理", "Python 程序设计"],
    )
    assert result == "Python 程序设计"


def test_uncertain_question_is_not_guessed_from_keywords():
    result = resolve_question_subject(
        "",
        "求矩阵 A 的特征值",
        custom_subjects=["数据库原理", "Python 程序设计"],
    )
    assert result == UNCONFIRMED_COURSE


def test_auto_save_matches_exact_course_name():
    cfg = SimpleNamespace(
        auto_save_enabled=True,
        auto_save_all_subjects=False,
        auto_save_subjects=["数据库原理"],
        custom_subjects=["数据库原理", "Python 程序设计"],
    )
    assert evaluate_auto_save("数据库原理", cfg) == (True, "数据库原理")
    assert evaluate_auto_save("Python 程序设计", cfg) == (False, "Python 程序设计")
