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


if __name__ == "__main__":
    mcp.run()
