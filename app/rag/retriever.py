"""检索：倒排召回 + 加权打分 + 片段窗口。

打分 = 0.75 * IDF 加权词项覆盖率 + 0.25 * 命中密度。
覆盖率决定「这段是否真的在讲这个问题」，密度只做微调，避免长段落靠重复刷分。
"""

from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass, field

from app.config import Settings
from app.db import connect
from app.rag.terms import query_terms

MAX_TERMS = 24
SNIPPET_RADIUS = 120
# 判重时要求两块实际重叠的字数下限；切片默认 overlap=80，取 20 留出余量
DEDUPE_OVERLAP = 20


@dataclass
class Retrieved:
    chunk_id: str
    doc_id: str
    title: str
    course: str
    page: int | None
    heading: str
    seq: int
    text: str
    snippet: str
    score: float
    coverage: float
    matched_terms: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        parts = [self.title]
        if self.page:
            # 与 Prompt 里的出处写法统一为「第 N 页」，避免同一份回答出现 p.2 与 第2页 两套
            parts.append(f"第{self.page}页")
        if self.heading:
            parts.append(self.heading)
        return " · ".join(parts)


def _weights(conn: sqlite3.Connection, terms: list[str]) -> tuple[dict[str, float], float]:
    """给每个查询词项算 idf。

    注意：**语料里完全没出现过的词项也必须有权重**，否则 coverage 会被高估——
    一个只有「计算」两个字能匹配到的无关问题，会因为其它词项被忽略而拿到满分。
    未登录词按 df=0.5 处理，权重高于任何已登录词，等价于「最该被匹配、却一个都没匹配」。
    """
    marks = ",".join("?" * len(terms))
    total = conn.execute("SELECT COUNT(*) c FROM chunks").fetchone()["c"] or 1
    rows = conn.execute(
        f"SELECT term, COUNT(*) df FROM chunk_terms WHERE term IN ({marks}) GROUP BY term", terms
    ).fetchall()
    df_map = {r["term"]: r["df"] for r in rows}
    weights = {
        t: math.log(1 + total / max(0.5, float(df_map.get(t, 0)))) for t in terms
    }
    return weights, sum(weights.values())


def _snippet(text: str, terms: list[str]) -> str:
    low = text.lower()
    pos = -1
    for term in sorted(terms, key=len, reverse=True):
        pos = low.find(term)
        if pos >= 0:
            break
    if pos < 0:
        return text[: SNIPPET_RADIUS * 2] + ("…" if len(text) > SNIPPET_RADIUS * 2 else "")
    start = max(0, pos - SNIPPET_RADIUS)
    end = min(len(text), pos + SNIPPET_RADIUS)
    return ("…" if start > 0 else "") + text[start:end] + ("…" if end < len(text) else "")


def search(
    query: str,
    settings: Settings,
    top_k: int | None = None,
    course: str | None = None,
) -> list[Retrieved]:
    terms = query_terms(query)[:MAX_TERMS]
    if not terms:
        return []
    top_k = top_k or settings.top_k

    conn = connect(settings.db_path)
    try:
        weights, total_weight = _weights(conn, terms)
        marks = ",".join("?" * len(terms))
        rows = conn.execute(
            f"""
            SELECT ct.chunk_id, SUM(ct.tf) hits, COUNT(*) matched
            FROM chunk_terms ct
            WHERE ct.term IN ({marks})
            GROUP BY ct.chunk_id
            ORDER BY matched DESC, hits DESC
            LIMIT ?
            """,
            (*terms, settings.candidate_k),
        ).fetchall()
        if not rows:
            return []

        ids = [r["chunk_id"] for r in rows]
        id_marks = ",".join("?" * len(ids))
        sql = f"""
            SELECT c.id, c.doc_id, c.seq, c.page, c.heading, c.text,
                   d.title, d.course
            FROM chunks c JOIN documents d ON d.id = c.doc_id
            WHERE c.id IN ({id_marks})
        """
        params: list = list(ids)
        if course:
            sql += " AND d.course = ?"
            params.append(course)
        detail = {r["id"]: r for r in conn.execute(sql, params)}
        term_map: dict[str, set[str]] = {}
        for tr in conn.execute(
            f"SELECT chunk_id, term FROM chunk_terms WHERE chunk_id IN ({id_marks}) AND term IN ({marks})",
            (*ids, *terms),
        ):
            term_map.setdefault(tr["chunk_id"], set()).add(tr["term"])

        results: list[Retrieved] = []
        for row in rows:
            d = detail.get(row["chunk_id"])
            if d is None:
                continue
            matched = [t for t in terms if t in term_map.get(row["chunk_id"], ())]
            matched_weight = sum(weights.get(t, 0.0) for t in matched)
            coverage = matched_weight / total_weight if total_weight else 0.0
            density = min(1.0, row["hits"] / 8.0)
            score = 0.75 * coverage + 0.25 * density
            results.append(
                Retrieved(
                    chunk_id=d["id"],
                    doc_id=d["doc_id"],
                    title=d["title"],
                    course=d["course"],
                    page=d["page"],
                    heading=d["heading"],
                    seq=d["seq"],
                    text=d["text"],
                    snippet=_snippet(d["text"], matched or terms),
                    score=round(score, 4),
                    coverage=round(coverage, 4),
                    matched_terms=matched,
                )
            )
    finally:
        conn.close()

    results.sort(key=lambda r: (-r.score, r.doc_id, r.seq))
    return _dedupe(results)[:top_k]


def _shared_tail_head(a: str, b: str, limit: int = 200) -> int:
    """a 的尾部与 b 的头部最长的公共片段长度，用来判断两块是否真的重叠。"""
    a_tail = a[-limit:]
    b_head = b[:limit]
    for n in range(min(len(a_tail), len(b_head)), 0, -1):
        if a_tail[-n:] == b_head[:n]:
            return n
    return 0


def _dedupe(items: list[Retrieved]) -> list[Retrieved]:
    """同一页内相邻切片内容高度重叠，只保留得分更高的那块。

    判重必须同时满足「同页 + seq 相邻 + 文本确有重叠」：`indexer` 是逐页调用
    `chunk_text` 的，页与页之间没有重叠窗口，跨页两块 seq 只差 1 但内容毫不相干。
    只看 seq 会把下一页的内容整块当重复丢掉（Issue #9）。
    """
    kept: list[Retrieved] = []
    for item in items:
        dup = any(
            k.doc_id == item.doc_id
            and k.page == item.page
            and abs(k.seq - item.seq) <= 1
            and _shared_tail_head(k.text, item.text) >= DEDUPE_OVERLAP
            for k in kept
        )
        if not dup:
            kept.append(item)
    return kept
