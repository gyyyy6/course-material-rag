"""把检索能力暴露成 MCP 工具，任何支持 MCP 的 Agent 都能调用。

需要可选依赖：pip install -e ".[mcp]"
运行：python -m mcp_server.server

这是 P2 项，骨架已就绪，联调与截图待 M3 负责人在 W4 完成。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import settings  # noqa: E402
from app.db import init_db  # noqa: E402
from app.rag import answer as answerer  # noqa: E402
from app.rag import retriever  # noqa: E402

try:
    from mcp.server.fastmcp import FastMCP
except ImportError:  # pragma: no cover
    raise SystemExit('缺少依赖：pip install -e ".[mcp]"') from None

mcp = FastMCP("course-material-rag")


@mcp.tool()
def search_course_materials(query: str, top_k: int = 5) -> list[dict]:
    """检索本地课程资料，返回片段与出处。用于「课程资料里怎么说的」这类问题。"""
    init_db(settings.db_path)
    hits = retriever.search(query, settings, top_k=top_k)
    return [
        {
            "title": h.title,
            "page": h.page,
            "heading": h.heading,
            "snippet": h.snippet,
            "score": h.score,
        }
        for h in hits
    ]


@mcp.tool()
def ask_course_materials(question: str) -> dict:
    """基于本地课程资料回答问题。资料不足时会拒答，不会编造。"""
    init_db(settings.db_path)
    hits = retriever.search(question, settings)
    result = answerer.answer(question, hits, settings)
    return result.as_dict()


if __name__ == "__main__":
    mcp.run()
