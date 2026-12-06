"""Subject classification, alias normalization, and auto-save policy evaluation."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .config import AppConfig


BUILTIN_SUBJECTS: list[str] = [
    "高等数学",
    "线性代数",
    "概率论与数理统计",
    "大学物理",
    "大学英语",
    "计算机基础与编程",
    "数据结构与算法",
    "操作系统与计网",
    "马克思主义基本原理",
    "毛概与习概",
    "中国近现代史纲要",
    "思想道德与法治",
    "形势与政策",
    "化学与材料",
    "生物与医学",
    "经济与管理",
    "电路与电子技术",
    "工程力学与机械",
]

SUBJECT_ALIASES: dict[str, str] = {
    "高数": "高等数学",
    "微积分": "高等数学",
    "数学分析": "高等数学",
    "数学": "高等数学",
    "线代": "线性代数",
    "矩阵": "线性代数",
    "概率论": "概率论与数理统计",
    "数理统计": "概率论与数理统计",
    "概率": "概率论与数理统计",
    "大物": "大学物理",
    "物理": "大学物理",
    "物理学": "大学物理",
    "英语": "大学英语",
    "大学外语": "大学英语",
    "计算机": "计算机基础与编程",
    "程序设计": "计算机基础与编程",
    "c语言": "计算机基础与编程",
    "python": "计算机基础与编程",
    "java": "计算机基础与编程",
    "数据结构": "数据结构与算法",
    "算法": "数据结构与算法",
    "操作系统": "操作系统与计网",
    "计算机网络": "操作系统与计网",
    "计网": "操作系统与计网",
    "马原": "马克思主义基本原理",
    "马克思主义": "马克思主义基本原理",
    "毛概": "毛概与习概",
    "习概": "毛概与习概",
    "中特": "毛概与习概",
    "习近平新时代中国特色社会主义思想": "毛概与习概",
    "近代史": "中国近现代史纲要",
    "史纲": "中国近现代史纲要",
    "中国近代史": "中国近现代史纲要",
    "思修": "思想道德与法治",
    "思法": "思想道德与法治",
    "思想道德修养与法律基础": "思想道德与法治",
    "形策": "形势与政策",
    "化学": "化学与材料",
    "有机化学": "化学与材料",
    "无机化学": "化学与材料",
    "材料": "化学与材料",
    "生物": "生物与医学",
    "医学": "生物与医学",
    "生理学": "生物与医学",
    "经济学": "经济与管理",
    "管理学": "经济与管理",
    "会计": "经济与管理",
    "电路": "电路与电子技术",
    "模电": "电路与电子技术",
    "数电": "电路与电子技术",
    "电工": "电路与电子技术",
    "信号与系统": "电路与电子技术",
    "力学": "工程力学与机械",
    "理论力学": "工程力学与机械",
    "材料力学": "工程力学与机械",
    "机械": "工程力学与机械",
}

SUBJECT_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("高等数学", ("导数", "积分", "微分", "极限", "泰勒", "级数", "拉格朗日", "洛必达", "偏导", "二重积分", "微分方程")),
    ("线性代数", ("矩阵", "行列式", "特征值", "特征向量", "线性相关", "秩", "向量空间", "正交", "二次型")),
    ("概率论与数理统计", ("概率", "随机变量", "期望", "方差", "正态分布", "泊松", "贝叶斯", "置信区间", "假设检验")),
    ("大学物理", ("牛顿", "动量", "角动量", "麦克斯韦", "电场", "磁场", "洛伦兹", "干涉", "衍射", "热力学", "简谐振动")),
    ("大学英语", ("vocabulary", "grammar", "reading comprehension", "translate", "synonym", "passage")),
    ("数据结构与算法", ("二叉树", "链表", "栈", "队列", "时间复杂度", "快速排序", "哈希表", "图遍历", "动态规划", "红黑树")),
    ("操作系统与计网", ("进程", "线程", "死锁", "虚拟内存", "页表", "tcp", "udp", "http", "ip地址", "osi", "子网掩码")),
    ("计算机基础与编程", ("python", "java", "c++", "指针", "递归", "面向对象", "编译", "sql", "数据库", "函数")),
    ("马克思主义基本原理", ("唯物论", "辩证法", "剩余价值", "生产力", "生产关系", "经济基础", "上层建筑", "实践与认识")),
    ("毛概与习概", ("社会主义初级阶段", "改革开放", "中国式现代化", "新发展理念", "毛泽东思想", "邓小平理论", "人类命运共同体")),
    ("中国近现代史纲要", ("鸦片战争", "辛亥革命", "五四运动", "抗日战争", "解放战争", "洋务运动", "戊戌变法", "遵义会议")),
    ("思想道德与法治", ("社会主义核心价值观", "道德修养", "宪法", "民法典", "法治", "人生观", "爱国主义")),
    ("形势与政策", ("二十届", "两会", "政府工作报告", "一带一路", "国际形势")),
    ("电路与电子技术", ("基尔霍夫", "欧姆定律", "戴维南", "放大器", "三极管", "运算放大器", "触发器", "逻辑门", "电容", "电感")),
    ("化学与材料", ("摩尔", "化学平衡", "氧化还原", "催化剂", "共价键", "ph值", "有机化合物", "苯环")),
    ("生物与医学", ("细胞", "dna", "rna", "蛋白质", "酶", "代谢", "免疫", "基因", "染色体")),
    ("经济与管理", ("边际效用", "gdp", "通货膨胀", "供给与需求", "机会成本", "财务报表", "管理职能")),
    ("工程力学与机械", ("弯矩", "剪力", "应力", "应变", "静力平衡", "齿轮", "自由度", "扭矩")),
]


def get_all_candidate_subjects(custom_subjects: list[str] | None = None) -> list[str]:
    """Combine built-in subjects and user-defined custom subjects preserving order."""
    seen: set[str] = set()
    merged: list[str] = []
    for item in [*BUILTIN_SUBJECTS, *(custom_subjects or [])]:
        clean = str(item or "").strip()
        if clean and clean not in seen:
            seen.add(clean)
            merged.append(clean)
    return merged


def normalize_subject(raw_subject: str, candidates: list[str]) -> str:
    """Normalize an AI-returned or user-provided subject against candidates & aliases."""
    s = re.sub(r"[\s\[\]【】()（）\"'“”]+", "", str(raw_subject or "")).strip()
    if not s:
        return ""
    low = s.lower()

    # 1. Exact candidate match
    for cand in candidates:
        if cand.lower() == low:
            return cand

    # 2. Alias map (then match candidate if present)
    if low in SUBJECT_ALIASES:
        canonical = SUBJECT_ALIASES[low]
        if canonical in candidates:
            return canonical
        return canonical

    for alias_key, canonical in SUBJECT_ALIASES.items():
        if alias_key in low and canonical in candidates:
            return canonical

    # 3. Substring match against candidates
    for cand in candidates:
        cand_low = cand.lower()
        if low in cand_low or cand_low in low:
            return cand

    # 4. Keep short clean subject text if reasonable
    if 2 <= len(s) <= 16:
        return s
    return ""


def infer_subject_from_text(
    title: str, options: str = "", candidates: list[str] | None = None
) -> str:
    """Heuristic keyword fallback when AI subject is unavailable or offline."""
    text = f"{title}\n{options}".lower()
    if not text.strip():
        return ""

    # First check custom subjects directly if their name appears in text
    for cand in candidates or []:
        if cand not in BUILTIN_SUBJECTS and cand.lower() in text:
            return cand

    best_subject = ""
    best_score = 0
    for subj, keywords in SUBJECT_KEYWORDS:
        score = sum(1 for kw in keywords if kw in text)
        if score > best_score:
            best_score = score
            best_subject = subj

    if best_score > 0:
        return best_subject

    # English-only stem heuristic
    latin_chars = len(re.findall(r"[A-Za-z]", title or ""))
    cjk_chars = len(re.findall(r"[\u4e00-\u9fff]", title or ""))
    if latin_chars >= 20 and latin_chars > cjk_chars * 2:
        return "大学英语"

    return ""


def resolve_question_subject(
    ai_subject: str,
    title: str,
    options: str = "",
    custom_subjects: list[str] | None = None,
) -> str:
    """Resolve final subject using AI classification first, then keyword fallback."""
    candidates = get_all_candidate_subjects(custom_subjects)
    norm = normalize_subject(ai_subject, candidates)
    if norm:
        return norm
    return infer_subject_from_text(title, options, candidates)


def evaluate_auto_save(subject: str, config: "AppConfig") -> tuple[bool, str]:
    """Decide whether a question should be auto-saved and into which review group."""
    if not getattr(config, "auto_save_enabled", False):
        return (False, "")

    clean_subj = str(subject or "").strip()
    if getattr(config, "auto_save_all_subjects", False):
        return (True, clean_subj or "未分类学科")

    checked = [
        str(s).strip()
        for s in (getattr(config, "auto_save_subjects", None) or [])
        if str(s).strip()
    ]
    if not checked or not clean_subj:
        return (False, "")

    candidates = get_all_candidate_subjects(getattr(config, "custom_subjects", None))
    norm_subj = normalize_subject(clean_subj, candidates) or clean_subj
    norm_low = norm_subj.lower()

    for target in checked:
        norm_target = normalize_subject(target, candidates) or target
        t_low = norm_target.lower()
        if norm_low == t_low or target.lower() == clean_subj.lower():
            return (True, target)
        if len(norm_low) >= 2 and (norm_low in t_low or t_low in norm_low):
            return (True, target)

    return (False, "")
