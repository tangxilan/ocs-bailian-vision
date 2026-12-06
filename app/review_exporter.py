"""Offline HTML (printable/interactive) and Markdown exporter for review questions."""

from __future__ import annotations

import html
from datetime import datetime, timezone
from typing import Any


_TYPE_LABELS = {
    "single": "单选题",
    "multiple": "多选题",
    "judgement": "判断题",
    "completion": "填空题",
    "unknown": "题目",
}


def _now_str() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M")


def export_review_html(
    questions: list[dict[str, Any]],
    title: str = "OCS 错题与重点复习讲义",
) -> str:
    """Render selected/saved questions into a self-contained printable & interactive HTML page."""
    safe_title = html.escape(title or "OCS 错题与重点复习讲义")
    exported_at = _now_str()

    cards_html: list[str] = []
    for idx, q in enumerate(questions, start=1):
        q_type = _TYPE_LABELS.get(str(q.get("q_type") or "unknown"), "题目")
        group = html.escape(str(q.get("review_group") or "默认复习本"))
        mastered = bool(q.get("mastered"))
        q_title = html.escape(str(q.get("title") or ""))
        q_options = html.escape(str(q.get("options") or ""))
        q_answer = html.escape(str(q.get("answer") or ""))
        q_analysis = html.escape(str(q.get("analysis") or ""))
        q_note = html.escape(str(q.get("review_note") or ""))

        thumbs = q.get("image_thumbnails") or []
        imgs_html = ""
        if thumbs:
            img_tags = "".join(
                f'<figure class="img-fig"><figcaption>[图片{i}]</figcaption>'
                f'<img src="{html.escape(str(src))}" alt="图片{i}" /></figure>'
                for i, src in enumerate(thumbs, start=1)
            )
            imgs_html = f'<div class="imgs">{img_tags}</div>'

        opts_html = f'<pre class="options">{q_options}</pre>' if q_options else ""
        analysis_html = (
            f'<div class="analysis"><strong>解析：</strong>{q_analysis}</div>'
            if q_analysis
            else ""
        )
        note_html = (
            f'<div class="note"><strong>我的笔记：</strong>{q_note}</div>'
            if q_note
            else ""
        )
        mastered_badge = (
            '<span class="badge mastered">已掌握</span>'
            if mastered
            else '<span class="badge pending">待复习</span>'
        )

        cards_html.append(
            f"""
            <article class="card" data-mastered="{'1' if mastered else '0'}">
              <div class="meta">
                <span class="num">#{idx}</span>
                <span class="badge type">{html.escape(q_type)}</span>
                <span class="badge group">{group}</span>
                {mastered_badge}
              </div>
              <div class="stem">{q_title}</div>
              {imgs_html}
              {opts_html}
              <div class="answer-box" onclick="this.classList.remove('masked')">
                <div class="answer"><strong>答案：</strong>{q_answer}</div>
                {analysis_html}
                {note_html}
              </div>
            </article>
            """
        )

    body_cards = (
        "\n".join(cards_html)
        if cards_html
        else '<p class="empty">当前没有可导出的题目。</p>'
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{safe_title}</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: "Microsoft YaHei", "PingFang SC", -apple-system, BlinkMacSystemFont, sans-serif;
      background: #f8fafc;
      color: #0f172a;
      line-height: 1.65;
    }}
    .topbar {{
      position: sticky;
      top: 0;
      z-index: 10;
      background: #ffffff;
      border-bottom: 1px solid #e2e8f0;
      padding: 12px 20px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 10px;
    }}
    .topbar h1 {{ margin: 0; font-size: 18px; }}
    .sub {{ color: #64748b; font-size: 12px; margin-left: 8px; }}
    .actions {{ display: flex; gap: 8px; flex-wrap: wrap; }}
    button {{
      border: 1px solid #cbd5e1;
      background: #fff;
      color: #0f172a;
      border-radius: 6px;
      padding: 6px 12px;
      font-size: 13px;
      cursor: pointer;
      font-weight: 600;
    }}
    button.primary {{
      background: #2563eb;
      border-color: #2563eb;
      color: #fff;
    }}
    .container {{ max-width: 900px; margin: 20px auto; padding: 0 16px 40px; }}
    .card {{
      background: #fff;
      border: 1px solid #e2e8f0;
      border-radius: 10px;
      padding: 16px 18px;
      margin-bottom: 14px;
      break-inside: avoid;
    }}
    .meta {{ display: flex; gap: 8px; align-items: center; flex-wrap: wrap; margin-bottom: 8px; }}
    .num {{ font-weight: 700; color: #2563eb; }}
    .badge {{
      font-size: 11px;
      padding: 2px 8px;
      border-radius: 999px;
      background: #e2e8f0;
      color: #334155;
      font-weight: 600;
    }}
    .badge.type {{ background: #dbeafe; color: #1d4ed8; }}
    .badge.group {{ background: #f1f5f9; color: #475569; }}
    .badge.mastered {{ background: #d1fae5; color: #047857; }}
    .badge.pending {{ background: #fef3c7; color: #b45309; }}
    .stem {{ font-weight: 600; font-size: 15px; white-space: pre-wrap; margin-bottom: 8px; }}
    .options {{
      margin: 8px 0;
      padding: 10px 12px;
      background: #f8fafc;
      border-radius: 6px;
      font-family: inherit;
      font-size: 14px;
      white-space: pre-wrap;
      word-break: break-word;
    }}
    .imgs {{ display: flex; flex-wrap: wrap; gap: 10px; margin: 8px 0; }}
    .img-fig {{
      margin: 0;
      border: 1px solid #cbd5e1;
      border-radius: 6px;
      padding: 6px;
      background: #fff;
      text-align: center;
    }}
    .img-fig figcaption {{ font-size: 11px; color: #64748b; margin-bottom: 4px; }}
    .img-fig img {{ max-width: 280px; max-height: 200px; object-fit: contain; display: block; }}
    .answer-box {{
      margin-top: 10px;
      background: #ecfdf5;
      border-left: 4px solid #10b981;
      padding: 10px 12px;
      border-radius: 6px;
    }}
    .answer-box.masked > * {{ filter: blur(6px); user-select: none; }}
    .answer-box.masked {{ cursor: pointer; position: relative; }}
    .answer-box.masked::after {{
      content: "点击显示答案与解析";
      position: absolute;
      inset: 0;
      display: flex;
      align-items: center;
      justify-content: center;
      color: #047857;
      font-weight: 700;
      font-size: 13px;
    }}
    .analysis {{ margin-top: 6px; font-size: 13px; color: #334155; white-space: pre-wrap; }}
    .note {{ margin-top: 6px; font-size: 13px; color: #92400e; background: #fef3c7; padding: 6px 8px; border-radius: 4px; white-space: pre-wrap; }}
    .empty {{ text-align: center; color: #64748b; padding: 40px 0; }}
    @media print {{
      body {{ background: #fff; }}
      .topbar {{ display: none; }}
      .answer-box.masked > * {{ filter: none; }}
      .answer-box.masked::after {{ display: none; }}
    }}
  </style>
</head>
<body>
  <div class="topbar">
    <div>
      <h1>{safe_title}<span class="sub">共 {len(questions)} 题 · 导出时间 {exported_at}</span></h1>
    </div>
    <div class="actions">
      <button id="toggleAnswersBtn" onclick="toggleAllAnswers()">隐藏答案自测</button>
      <button id="toggleMasteredBtn" onclick="togglePendingOnly()">仅看未掌握</button>
      <button class="primary" onclick="window.print()">打印 / 另存为 PDF</button>
    </div>
  </div>
  <main class="container">
    {body_cards}
  </main>
  <script>
    let answersHidden = false;
    let pendingOnly = false;
    function toggleAllAnswers() {{
      answersHidden = !answersHidden;
      document.querySelectorAll('.answer-box').forEach(el => el.classList.toggle('masked', answersHidden));
      document.getElementById('toggleAnswersBtn').textContent = answersHidden ? '显示全部答案' : '隐藏答案自测';
    }}
    function togglePendingOnly() {{
      pendingOnly = !pendingOnly;
      document.querySelectorAll('.card').forEach(el => {{
        el.style.display = (pendingOnly && el.dataset.mastered === '1') ? 'none' : '';
      }});
      document.getElementById('toggleMasteredBtn').textContent = pendingOnly ? '显示全部题目' : '仅看未掌握';
    }}
  </script>
</body>
</html>
"""


def export_review_markdown(
    questions: list[dict[str, Any]],
    title: str = "OCS 复习题库",
) -> str:
    """Render selected/saved questions into clean Markdown with optional images."""
    lines: list[str] = [
        f"# {title or 'OCS 复习题库'}",
        "",
        f"> 共 {len(questions)} 题 · 导出时间：{_now_str()}",
        "",
        "---",
        "",
    ]

    for idx, q in enumerate(questions, start=1):
        q_type = _TYPE_LABELS.get(str(q.get("q_type") or "unknown"), "题目")
        group = str(q.get("review_group") or "默认复习本")
        status = "已掌握" if q.get("mastered") else "待复习"
        lines.append(f"## {idx}. [{q_type}] ({group} · {status})")
        lines.append("")
        lines.append(str(q.get("title") or "").strip())
        lines.append("")

        thumbs = q.get("image_thumbnails") or []
        for i, src in enumerate(thumbs, start=1):
            lines.append(f"![图片{i}]({src})")
            lines.append("")

        options = str(q.get("options") or "").strip()
        if options:
            for opt_line in options.splitlines():
                lines.append(f"- {opt_line.strip()}")
            lines.append("")

        lines.append(f"**答案：** {str(q.get('answer') or '').strip()}")
        analysis = str(q.get("analysis") or "").strip()
        if analysis:
            lines.append(f"**解析：** {analysis}")
        note = str(q.get("review_note") or "").strip()
        if note:
            lines.append(f"**我的笔记：** {note}")
        lines.append("")
        lines.append("---")
        lines.append("")

    return "\n".join(lines)
