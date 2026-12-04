"""引用可点开性审计：回答里的每个引用编号是否都能落到库里的真实片段。

PRD §7 给「引用可点开率 100%」写的测法是「引用校验 + 人工抽查」——抽查不可复现，
等于这条指标一直没被真正测过。这里把它变成纯函数，`run_eval.py` 与测试共用同一套判据：

1. 正文里出现的 `[n]` 必须落在 1..引用条数 之间（`[0]` 也算越界，编号从 1 开始）
2. 每条引用的 chunk_id 必须能在库里查到，且 doc_id / title / page / heading 与库一致
3. 引用片段（去掉首尾省略号后）必须是该切片原文的子串——否则「可点开」看到的就不是原文

三条任意一条不满足，这条回答就算「点不开」。
"""

from __future__ import annotations

import re

from app.db import session

CITE_RE = re.compile(r"\[(\d{1,2})\]")
ELLIPSIS = "…"


def audit(text: str, citations: list[dict], db_path) -> list[str]:
    """返回问题清单；空列表表示这条回答的引用全部可点开。"""
    problems: list[str] = []
    marks = [int(m) for m in CITE_RE.findall(text or "")]

    if marks:
        low, high = min(marks), max(marks)
        if low < 1:
            problems.append(f"出现非法编号 [{low}]，引用编号从 1 开始")
        if high > len(citations):
            problems.append(f"编号 [{high}] 越界，实际只有 {len(citations)} 条引用")

    if not citations:
        return problems

    # 必须用 session()：裸 connect() 是 sqlite3.Connection，with 只管事务不管关闭，
    # 连接不关会在 Windows 上把库文件锁住，下一个测试删库直接 PermissionError。
    with session(db_path) as conn:
        for order, cite in enumerate(citations, start=1):
            label = cite.get("index", order)
            chunk_id = cite.get("chunk_id")
            row = conn.execute(
                """
                SELECT c.id, c.doc_id, c.page, c.heading, c.text, d.title
                FROM chunks c JOIN documents d ON d.id = c.doc_id
                WHERE c.id = ?
                """,
                (chunk_id,),
            ).fetchone()
            if row is None:
                problems.append(f"[{label}] chunk_id={chunk_id} 在库里不存在")
                continue

            for key, actual in (
                ("doc_id", row["doc_id"]),
                ("title", row["title"]),
                ("page", row["page"]),
                ("heading", row["heading"]),
            ):
                if cite.get(key) != actual:
                    problems.append(
                        f"[{label}] {key} 与库不一致：接口给 {cite.get(key)!r}，库里是 {actual!r}"
                    )

            snippet = (cite.get("snippet") or "").strip(ELLIPSIS)
            if snippet and snippet not in row["text"]:
                problems.append(f"[{label}] 引用片段与原文对不上，定位不到出处")

    return problems
