"""文本切片。

按段落聚合到目标长度，超长段落再按句子切；重叠窗口避免答案被切断在边界。
每个切片带上 page / heading，用于「来源引用」精确到页与标题。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

SENTENCE_END = re.compile(r"(?<=[。！？!?；;])\s*|\n+")
HEADING = re.compile(r"^\s{0,3}(#{1,6}\s+|第[一二三四五六七八九十百\d]+[章节部分]\s*)")


@dataclass
class Chunk:
    seq: int
    text: str
    page: int | None
    heading: str


def _split_sentences(text: str) -> list[str]:
    parts = [p.strip() for p in SENTENCE_END.split(text)]
    return [p for p in parts if p]


def _hard_split(sentence: str, size: int, overlap: int) -> list[str]:
    """单句超过 size 时的兜底切分。

    没有标点的长段落（表格转文本、代码注释、粘贴的公众号文章）切不出句子，
    必须按字符硬切，否则会产出远超 size 的巨块，直接影响检索打分与上下文预算。
    """
    step = max(1, size - overlap)
    return [sentence[i : i + size] for i in range(0, len(sentence), step)]


def chunk_text(
    text: str,
    size: int = 400,
    overlap: int = 80,
    page: int | None = None,
) -> list[Chunk]:
    if size <= 0:
        raise ValueError("size 必须为正整数")
    if overlap < 0 or overlap >= size:
        raise ValueError("overlap 必须满足 0 <= overlap < size")

    chunks: list[Chunk] = []
    heading = ""
    buf: list[str] = []
    buf_len = 0
    seq = 0

    def flush() -> None:
        nonlocal buf, buf_len, seq
        if not buf:
            return
        body = "".join(buf).strip()
        if body:
            chunks.append(Chunk(seq=seq, text=body, page=page, heading=heading))
            seq += 1
            # 保留尾部 overlap 个字符作为下一块的上下文
            tail = body[-overlap:] if overlap else ""
            buf = [tail] if tail else []
            buf_len = len(tail)
        else:
            buf, buf_len = [], 0

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if HEADING.match(line):
            flush()
            heading = HEADING.sub("", line).strip()
            buf, buf_len = [], 0
            continue
        for sentence in _split_sentences(line):
            if len(sentence) > size:
                # 单句就超长（无标点段落）：先落盘已有内容，再按字符硬切
                flush()
                buf, buf_len = [], 0
                for piece in _hard_split(sentence, size, overlap):
                    chunks.append(Chunk(seq=seq, text=piece, page=page, heading=heading))
                    seq += 1
                continue
            if buf_len + len(sentence) > size and buf_len > overlap:
                flush()
            buf.append(sentence)
            buf_len += len(sentence)

    if buf:
        body = "".join(buf).strip()
        if body and (not chunks or chunks[-1].text != body):
            chunks.append(Chunk(seq=seq, text=body, page=page, heading=heading))
    return chunks
