"""回答生成：抽取式兜底 / LLM 生成 + 引用校验 + 证据不足拒答。

扩展功能的核心在拒答：宁可说「资料里没有」，也不要编一个看起来合理的答案。
LLM 输出会做引用编号校验，出现越界编号或完全没有引用时，判定为不可信，
降级到抽取式回答并把这件事记进 trace —— 这既是安全兜底，也是报告里的纠偏证据。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.config import Settings
from app.rag import llm
from app.rag.retriever import Retrieved

CITE_RE = re.compile(r"\[(\d{1,2})\]")

ANSWER_PROMPT = """你是课程资料检索助手。只能依据「资料片段」回答，禁止使用片段以外的知识。

规则：
1. 每一条结论后面必须标注来源编号，格式如 [1]、[2]，编号必须存在于资料片段中。
2. 如果片段不足以回答问题，只输出四个字：资料不足
3. 不要复述规则，不要写「根据资料」这类套话，直接给答案。
4. 用中文回答，控制在 200 字以内。

资料片段：
{snippets}

学生提问：{question}
回答："""


@dataclass
class Citation:
    index: int
    doc_id: str
    title: str
    page: int | None
    heading: str
    chunk_id: str
    snippet: str
    score: float

    def as_dict(self) -> dict:
        return {
            "index": self.index,
            "doc_id": self.doc_id,
            "title": self.title,
            "page": self.page,
            "heading": self.heading,
            "chunk_id": self.chunk_id,
            "snippet": self.snippet,
            "score": self.score,
        }


@dataclass
class AnswerResult:
    text: str
    citations: list[Citation]
    abstained: bool
    strategy: str
    reason: str = ""
    citation_ok: bool = True
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "answer": self.text,
            "citations": [c.as_dict() for c in self.citations],
            "abstained": self.abstained,
            "strategy": self.strategy,
            "reason": self.reason,
            "citation_ok": self.citation_ok,
            "notes": self.notes,
        }


def _snippets_for_prompt(hits: list[Retrieved]) -> str:
    blocks = []
    for i, h in enumerate(hits, start=1):
        loc = f"《{h.title}》" + (f" 第{h.page}页" if h.page else "") + (f" {h.heading}" if h.heading else "")
        blocks.append(f"[{i}] {loc}\n{h.text}")
    return "\n\n".join(blocks)


def _extractive(question: str, hits: list[Retrieved]) -> str:
    lead = hits[0]
    lines = [f"资料中最相关的内容（出处：{lead.label}）：", lead.snippet]
    return "\n".join(lines)


def _check_citations(text: str, n_hits: int) -> tuple[bool, str]:
    marks = [int(m) for m in CITE_RE.findall(text)]
    if not marks:
        return False, "回答未标注任何来源编号"
    if min(marks) < 1:
        # 只判 max 的话 [0] 能混过去——编号从 1 开始，[0] 指向不存在的来源
        return False, f"出现非法来源编号 [{min(marks)}]，编号从 1 开始"
    if max(marks) > n_hits:
        return False, f"出现越界来源编号 [{max(marks)}]，仅有 {n_hits} 条资料"
    return True, ""


def answer(question: str, hits: list[Retrieved], settings: Settings) -> AnswerResult:
    if not hits:
        return AnswerResult(
            text="资料库里没有检索到相关内容。可以换个说法，或先把对应课程的资料导入。",
            citations=[],
            abstained=True,
            strategy="abstain",
            reason="zero_hit",
        )

    top = hits[0]
    if top.score < settings.abstain_threshold:
        return AnswerResult(
            text=(
                f"检索到的最相关片段与问题关联度偏低（得分 {top.score:.2f}，阈值 "
                f"{settings.abstain_threshold:.2f}），为避免给出没有依据的答案，这里不作回答。"
                "建议补充更具体的关键词（课程名、章节、作业编号）。"
            ),
            citations=[_cite(i, h) for i, h in enumerate(hits[:3], start=1)],
            abstained=True,
            strategy="abstain",
            reason="low_score",
        )

    citations = [_cite(i, h) for i, h in enumerate(hits, start=1)]

    if settings.llm_enabled:
        prompt = ANSWER_PROMPT.format(snippets=_snippets_for_prompt(hits), question=question)
        try:
            text = llm.chat([{"role": "user", "content": prompt}], settings)
        except llm.LLMError as exc:
            return AnswerResult(
                text=_extractive(question, hits),
                citations=citations,
                abstained=False,
                strategy="extractive",
                reason="llm_unavailable",
                notes=[f"LLM 调用失败，已降级抽取式：{exc}"],
            )

        if text.replace("。", "").strip().startswith("资料不足"):
            return AnswerResult(
                text="现有资料不足以回答这个问题。可以补充相关课件或作业说明后再试。",
                citations=citations[:3],
                abstained=True,
                strategy="llm",
                reason="model_abstain",
            )

        ok, why = _check_citations(text, len(hits))
        if not ok:
            return AnswerResult(
                text=_extractive(question, hits),
                citations=citations,
                abstained=False,
                strategy="extractive",
                reason="citation_rejected",
                citation_ok=False,
                notes=[f"LLM 回答未通过引用校验（{why}），已降级抽取式"],
            )
        return AnswerResult(text=text, citations=citations, abstained=False, strategy="llm")

    return AnswerResult(
        text=_extractive(question, hits),
        citations=citations,
        abstained=False,
        strategy="extractive",
    )


def _cite(index: int, hit: Retrieved) -> Citation:
    return Citation(
        index=index,
        doc_id=hit.doc_id,
        title=hit.title,
        page=hit.page,
        heading=hit.heading,
        chunk_id=hit.chunk_id,
        snippet=hit.snippet,
        score=hit.score,
    )
