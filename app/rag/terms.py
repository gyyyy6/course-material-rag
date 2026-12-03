"""中英文词项切分。

中文按「二元组（bigram）」切分，英文/数字按单词切分。这是 RAG 检索里常见的
轻量折中：不需要分词词典，覆盖率高，代价是索引体积略大、语义泛化弱。
语义层面的泛化交给后续的向量检索（见 docs/02-系统设计.md 的演进路线）。
"""

from __future__ import annotations

import re
from collections import Counter

CJK = r"\u4e00-\u9fff"
_CJK_RUN = re.compile(f"[{CJK}]+")
_LATIN = re.compile(r"[A-Za-z][A-Za-z0-9_#+.-]*|\d+(?:\.\d+)*")

# 疑问词/虚词二元组，出现在查询里只会引入噪声
STOP_TERMS = {
    "什么", "怎么", "如何", "哪些", "哪个", "多少", "为什", "么是", "是不", "不是",
    "可以", "是否", "请问", "一下", "这个", "那个", "我们", "你们", "他们",
    "的话", "了吗", "呢", "的", "了", "吗", "和", "与", "及",
}
# 追问指代：出现这些词说明当前问题依赖上下文
FOLLOWUP_MARKERS = (
    "那", "还有", "它", "他", "这个", "那个", "上面", "刚才", "前面", "再", "继续",
    "第二个", "下一个", "同样", "其中",
)


def cjk_ngrams(text: str, n: int = 2) -> list[str]:
    grams: list[str] = []
    for run in _CJK_RUN.findall(text):
        if len(run) < n:
            continue
        grams.extend(run[i : i + n] for i in range(len(run) - n + 1))
    return grams


def tokenize(text: str) -> list[str]:
    """把文本切成词项序列（保留重复，用于算 tf）。"""
    terms = [t.lower() for t in _LATIN.findall(text)]
    terms.extend(cjk_ngrams(text, 2))
    return [t for t in terms if t not in STOP_TERMS]


def term_counts(text: str) -> Counter[str]:
    return Counter(tokenize(text))


def query_terms(query: str) -> list[str]:
    """查询词项：去重、去停用词，按长度降序（长词更具体，优先匹配）。"""
    seen: dict[str, None] = {}
    for term in tokenize(query):
        if term not in STOP_TERMS:
            seen.setdefault(term, None)
    return sorted(seen, key=lambda t: (-len(t), t))


def is_followup(query: str) -> bool:
    """粗判是否为脱离上下文就无法理解的追问。"""
    q = query.strip()
    if len(q) <= 12:
        return any(q.startswith(m) or m in q[:4] for m in FOLLOWUP_MARKERS)
    return any(q.startswith(m) for m in ("那", "还有", "它"))
