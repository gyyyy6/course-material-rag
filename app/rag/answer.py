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

# 只回显与 top1 同一量级的引用：低于 top1 得分这个比例的片段不进引用列表，
# 因为课程资料里"沾边"的段很多，全塞进去会让回答引一堆与问题无关的来源。
CITE_MIN_RATIO = 0.4
CITE_LIMIT = 5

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


_CODE_FENCE = re.compile(r"^\s*```.*$", re.M)
_DASH_RULE = re.compile(r":?-{2,}:?")          # 表格分隔单元里的 --- / :--: / --
_PIPE_GAP = re.compile(r"\s*\|\s*")            # 管道两侧留一个空格
_PIPE_RUN = re.compile(r"(\|\s*){2,}")         # 连续管道归一成一个


def _plain_snippet(text: str) -> str:
    """把片段里的 Markdown 表格痕迹清掉，让回答正文可读（**仅用于正文**）。

    注意：chunker 处理表格时会把行内换行吃掉，整张表可能压成一行
    `| 项 | 规定 ||---|---|| 提交通道 |…`，所以不能只按「行首行尾」匹配，
    要直接在文本里清分隔单元、再把连续管道归一。这是**治标**：根因在 M1 的
    chunker 没保留换行，治本要切片时保留表格结构（已写进已知限制）。
    引用卡片仍返回原文 snippet —— citation_audit 要逐字比对原文。
    """
    out = _CODE_FENCE.sub("", text)
    out = _DASH_RULE.sub("", out)
    out = _PIPE_GAP.sub(" | ", out)
    out = _PIPE_RUN.sub(" | ", out)
    out = out.strip(" |")
    out = re.sub(r"\*\*(.+?)\*\*", r"\1", out)   # 去掉 Markdown 加粗标记
    out = re.sub(r"[ \t]+", " ", out)
    out = re.sub(r"\n{2,}", "\n", out)
    return out.strip()


def _extractive(question: str, hits: list[Retrieved]) -> str:
    lead = hits[0]
    lines = [f"资料中最相关的内容（出处：{lead.label}）：", _plain_snippet(lead.snippet)]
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


def _relevant_hits(hits: list[Retrieved], top_score: float) -> list[Retrieved]:
    """只保留与 top1 相关度同一量级的片段，供引用与生成共同使用。

    一条都不满足时至少保留 top1，避免出现「有答案但零引用」。
    """
    kept = [h for h in hits if h.score >= top_score * CITE_MIN_RATIO][:CITE_LIMIT]
    return kept or hits[:1]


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

    # top1 之外只留同量级的片段：引用、提示词、编号校验三处都基于同一份 hits，
    # 否则会出现「提示词里有 5 段、引用只回 3 条、模型标 [5] 被判越界」的自相矛盾。
    hits = _relevant_hits(hits, top.score)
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
            # 给模型一次纠正机会：把编号要求再讲一遍重调，仍不过才降级。
            # 这样能把「模型不会标号」和「这一次忘了标」分开——否则 notes 里
            # 全是同一条 citation_rejected，看不出两种情况的差别。
            retry = (
                prompt
                + "\n\n上一次的回答没有满足要求："
                + why
                + f"。请重新回答，每条结论后必须标注 [n]，n 在 1 到 {len(hits)} 之间。"
            )
            second = ""
            try:
                second = llm.chat([{"role": "user", "content": retry}], settings)
            except llm.LLMError:
                second = ""
            ok2, why2 = _check_citations(second, len(hits)) if second else (False, why)
            if ok2:
                return AnswerResult(
                    text=second,
                    citations=citations,
                    abstained=False,
                    strategy="llm",
                    notes=[f"首次回答未通过引用校验（{why}），重试后通过"],
                )
            return AnswerResult(
                text=_extractive(question, hits),
                citations=citations,
                abstained=False,
                strategy="extractive",
                reason="citation_rejected",
                citation_ok=False,
                notes=[f"LLM 回答未通过引用校验（{why}），重试一次仍未通过（{why2}），已降级抽取式"],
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
