"""把检索能力暴露成 MCP 工具，任何支持 MCP 的 Agent 都能调用。

依赖：`pip install -e ".[mcp]"`（mcp 1.x 或 2.x 均可，见下方导入兼容处理）
运行：`python -m mcp_server.server`（默认 stdio 传输）

工具返回值用 pydantic 模型声明，而不是裸 `list[dict]`：MCP 的工具 schema 由类型注解生成，
`list[dict]` 只能生成 `array<object>`，调用方看不到 title / page / score 这些字段，
等于「工具能调但不知道该读什么」。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pydantic import BaseModel, Field  # noqa: E402

from app.config import settings  # noqa: E402
from app.db import init_db  # noqa: E402
from app.db import session as db_session  # noqa: E402
from app.rag import answer as answerer  # noqa: E402
from app.rag import retriever  # noqa: E402

try:
    # mcp >= 2.0：FastMCP 更名为 MCPServer（tool() 与 run() 的签名未变）
    from mcp.server import MCPServer as FastMCP
except ImportError:  # pragma: no cover - 取决于安装的 mcp 版本
    try:
        from mcp.server.fastmcp import FastMCP  # mcp 1.x
    except ImportError:
        raise SystemExit('缺少依赖：pip install -e ".[mcp]"') from None


class MaterialHit(BaseModel):
    """一条检索结果。"""

    title: str = Field(description="资料标题（不含扩展名）")
    page: int | None = Field(default=None, description="PDF 页码，md/txt 为 null")
    heading: str = Field(default="", description="切片所在章节标题")
    snippet: str = Field(description="命中位置前后约 120 字的原文片段")
    score: float = Field(description="0~1 的相关度得分，低于拒答阈值即视为无证据")


class CitationOut(BaseModel):
    """回答里的一条来源引用。"""

    index: int = Field(description="正文中标注的编号，从 1 开始")
    title: str
    page: int | None = None
    heading: str = ""
    snippet: str
    score: float


class AnswerOut(BaseModel):
    """一次问答的结果。`abstained=true` 时 answer 是拒答说明，不应被当成结论。"""

    answer: str
    abstained: bool = Field(description="是否因证据不足而拒答")
    reason: str = Field(description="zero_hit / low_score / model_abstain / 空字符串")
    strategy: str = Field(description="llm / extractive / abstain")
    citation_ok: bool = Field(description="LLM 答案是否通过引用校验，false 表示已降级")
    citations: list[CitationOut] = Field(default_factory=list)


class ChunkOut(BaseModel):
    """文档里的一个切片。"""

    seq: int = Field(description="文档内顺序号，从 0 开始；按它排序就是原文顺序")
    page: int | None = Field(default=None, description="PDF 页码，md/txt 为 null")
    heading: str = Field(default="", description="该切片所属章节标题")
    text: str = Field(description="切片原文，未经改写")


class DocumentOut(BaseModel):
    """一篇资料的正文。`truncated=true` 说明只返回了前若干块，按 seq 往后翻不适用，需调大 max_chars。"""

    title: str
    course: str = Field(default="", description="课程名，来源为空则为空串")
    n_chunks: int = Field(description="该文档总块数")
    returned: int = Field(description="本次返回的块数，小于 n_chunks 即为被 max_chars 截断")
    truncated: bool
    chunks: list[ChunkOut] = Field(default_factory=list)


mcp = FastMCP("course-material-rag")


@mcp.tool()
def search_course_materials(query: str, top_k: int = 5) -> list[MaterialHit]:
    """检索本地课程资料，返回片段与出处。用于「课程资料里怎么说的」这类问题。"""
    init_db(settings.db_path)
    hits = retriever.search(query, settings, top_k=top_k)
    return [
        MaterialHit(
            title=h.title,
            page=h.page,
            heading=h.heading,
            snippet=h.snippet,
            score=h.score,
        )
        for h in hits
    ]


@mcp.tool()
def ask_course_materials(question: str) -> AnswerOut:
    """基于本地课程资料回答问题。资料不足时会拒答（abstained=true），不会编造。"""
    init_db(settings.db_path)
    hits = retriever.search(question, settings)
    result = answerer.answer(question, hits, settings)
    return AnswerOut(
        answer=result.text,
        abstained=result.abstained,
        reason=result.reason,
        strategy=result.strategy,
        citation_ok=result.citation_ok,
        citations=[
            CitationOut(
                index=c.index,
                title=c.title,
                page=c.page,
                heading=c.heading,
                snippet=c.snippet,
                score=c.score,
            )
            for c in result.citations
        ],
    )


@mcp.tool()
def get_document(title: str, max_chars: int = 6000) -> DocumentOut:
    """按标题读取一篇资料的正文（按原文顺序的切片）。

    search 只给 120 字片段，片段之外的上下文它看不到；需要通读、查上下文、核对
    「整段到底怎么写的」时调这个工具。标题先用 search_course_materials 的返回结果
    拿准确值，或直接传标题的一部分——只在唯一匹配时才自动补全，多篇匹配会报错
    并列出候选，避免 Agent 读错文档还以为是原文。
    """
    init_db(settings.db_path)
    with db_session(settings.db_path) as conn:
        row = conn.execute(
            "SELECT id, title, course FROM documents WHERE title = ?", (title.strip(),)
        ).fetchone()
        if row is None:
            fuzzy = conn.execute(
                "SELECT id, title, course FROM documents WHERE title LIKE ? ORDER BY title",
                (f"%{title.strip()}%",),
            ).fetchall()
            if not fuzzy:
                raise ValueError(f"没有标题含「{title}」的资料，先用 search_course_materials 找标题")
            if len(fuzzy) > 1:
                names = "、".join(r["title"] for r in fuzzy[:6])
                raise ValueError(f"「{title}」匹配到 {len(fuzzy)} 篇（{names}），请传完整标题")
            row = fuzzy[0]
        chunks = conn.execute(
            "SELECT seq, page, heading, text FROM chunks WHERE doc_id = ? ORDER BY seq",
            (row["id"],),
        ).fetchall()

    picked: list[ChunkOut] = []
    used = 0
    for c in chunks:
        # 第一块无论如何都返回，否则 max_chars 给小了会得到一篇空文档
        if picked and used + len(c["text"]) > max_chars:
            break
        picked.append(
            ChunkOut(seq=c["seq"], page=c["page"], heading=c["heading"], text=c["text"])
        )
        used += len(c["text"])
    return DocumentOut(
        title=row["title"],
        course=row["course"],
        n_chunks=len(chunks),
        returned=len(picked),
        truncated=len(picked) < len(chunks),
        chunks=picked,
    )


if __name__ == "__main__":
    mcp.run()
