"""MCP 联调验证：以 stdio 拉起 `mcp_server`，列出工具并真实调用。

用途：Issue #5 的验收证据。输出可直接贴进 `docs/过程证据/05-测试/m3_test_mcp联调.md`。
运行：`python scripts/verify_mcp.py`（退出码 0 = 全部通过）

设计说明：脚本自己完成「起服务 → 握手 → 列工具 → 调工具 → 校验字段 → 验拒答」，
不依赖 Cline 或任何外部 Agent，所以任何人 clone 下来都能复现同一份证据。

为什么断言要下钻到元素字段：mcp 2.x 给「返回 list」的工具包了一层
`{"result": [...]}`，顶层 properties 只有 `result` 一个键。只断言顶层非空的话，
把 `MaterialHit` 的五个字段全删光脚本照样 PASS——验的是包装，不是元素。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import settings  # noqa: E402

# 不要硬编码 ROOT/data：调用方设了 CMR_DATA_DIR 时，ensure_corpus 会往自定义目录导，
# 而子进程读的是 ROOT/data，两边不是同一个库，检索会全部落空。
DATA_DIR = settings.data_dir
DB_FILE = settings.db_path
EXPECT_SEARCH_FIELDS = {"title", "page", "heading", "snippet", "score"}
EXPECT_ASK_FIELDS = {"answer", "abstained", "reason", "strategy", "citation_ok", "citations"}
EXPECT_DOC_FIELDS = {"title", "course", "n_chunks", "returned", "truncated", "chunks"}
EXPECT_CHUNK_FIELDS = {"seq", "page", "heading", "text"}

EXPECT_OUTPUT_FIELDS = {
    "search_course_materials": EXPECT_SEARCH_FIELDS,
    "ask_course_materials": EXPECT_ASK_FIELDS,
    "get_document": EXPECT_DOC_FIELDS,
}
EXPECT_TOOLS = tuple(EXPECT_OUTPUT_FIELDS)


def schema_fields(schema: dict) -> tuple[set[str], set[str]]:
    """返回 (顶层字段, 元素/内层字段)。

    - 单一对象返回值（ask / get_document）：顶层即字段，内层为空
    - list 返回值（search）：顶层是 `result` 包装，内层是数组元素的字段
    """
    if not schema:
        return set(), set()
    defs = schema.get("$defs") or schema.get("definitions") or {}

    def deref(node: dict) -> dict:
        ref = node.get("$ref")
        if not ref:
            return node
        return defs.get(ref.rsplit("/", 1)[-1]) or {}

    props = schema.get("properties") or {}
    if schema.get("$ref"):
        return set(deref(schema).get("properties") or {}), set()
    if set(props) == {"result"}:
        items = deref(props["result"].get("items") or {})
        return set(props), set(items.get("properties") or {})
    return set(props), set()



def ensure_corpus() -> None:
    """库为空时导入 eval/corpus，保证脚本在全新 clone 上也能跑出结果。"""
    from app.config import settings
    from app.db import init_db
    from app.ingest.indexer import ingest_file, list_documents

    init_db(settings.db_path)
    if list_documents(settings):
        return
    corpus = ROOT / "eval" / "corpus"
    files = sorted(corpus.glob("*.md"))
    for path in files:
        ingest_file(path.name, path.read_bytes(), settings, course=path.stem.split("-")[0])
    print(f"[0] 语料为空，已导入 {len(files)} 篇（{corpus.name}）")


def _payload(res):
    """把 `call_tool` 的返回还原成 Python 对象。

    两代 SDK 的返回形状不一样，这里统一处理：
    - mcp 2.x：返回 list 的工具**每个元素给一条 TextContent**，并附带
      `structuredContent={"result": [...]}`；返回单个对象则只有一条 TextContent。
    - mcp 1.x：只有一条 TextContent，内容是完整 JSON。
    """
    structured = getattr(res, "structuredContent", None) or getattr(res, "structured_content", None)
    if isinstance(structured, dict) and isinstance(structured.get("result"), list):
        return structured["result"]

    parsed = []
    for item in res.content or []:
        text = getattr(item, "text", None)
        if text is None:
            continue
        try:
            parsed.append(json.loads(text))
        except json.JSONDecodeError:
            parsed.append(text)
    if len(parsed) == 1:
        return parsed[0]
    if parsed:
        return parsed
    return structured or {}


async def main() -> int:
    ensure_corpus()
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_server.server"],
        cwd=str(ROOT),
        env={
            **os.environ,
            "CMR_DATA_DIR": str(DATA_DIR),
            "CMR_DB_PATH": str(DB_FILE),
            "PYTHONIOENCODING": "utf-8",
        },
    )

    failures: list[str] = []
    # 服务端 stderr 收进临时文件：第 [5] 步故意让工具报错，子进程会把 traceback 打到
    # stderr，直接混进输出会让人以为联调坏了；只在真失败时打印尾部用于排查。
    # 必须是带 fileno 的真实文件——Windows 上子进程要拿它的句柄，StringIO 会抛
    # io.UnsupportedOperation: fileno。
    server_log = tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace")
    async with stdio_client(params, errlog=server_log) as (read, write):
        async with ClientSession(read, write) as session:
            info = await session.initialize()
            # mcp 2.x 的 InitializeResult 用 snake_case（server_info），1.x 是 serverInfo
            server = getattr(info, "server_info", None) or getattr(info, "serverInfo", None)
            print(f"[1] 握手成功：{server.name} v{server.version}")

            tools = (await session.list_tools()).tools
            names = {t.name for t in tools}
            print(f"[2] 工具数 {len(tools)}：{sorted(names)}")
            for name in EXPECT_TOOLS:
                if name not in names:
                    failures.append(f"缺少工具 {name}")
            for tool in tools:
                # mcp 2.x 用 input_schema / output_schema，1.x 用 inputSchema / outputSchema
                in_schema = (
                    getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", None) or {}
                )
                out_schema = (
                    getattr(tool, "output_schema", None) or getattr(tool, "outputSchema", None) or {}
                )
                props = list(in_schema.get("properties", {}))
                print(f"    - {tool.name}({', '.join(props)})")
                if not tool.description:
                    failures.append(f"{tool.name} 没有 description，Agent 无法判断何时调用")
                top, inner = schema_fields(out_schema)
                if not top:
                    failures.append(f"{tool.name} 的 outputSchema 为空，调用方看不到返回字段")
                    continue
                expect = EXPECT_OUTPUT_FIELDS.get(tool.name, set())
                actual = inner or top
                print(f"      outputSchema 字段：{sorted(actual)}")
                if expect and not expect <= actual:
                    failures.append(
                        f"{tool.name} 缺少字段 {sorted(expect - actual)}，"
                        "调用方读不到（断言看元素字段，不看 result 包装）"
                    )
                if tool.name == "get_document" and inner:
                    failures.append("get_document 返回单个对象，不应出现 result 包装")


            print('\n[3] 调用 search_course_materials("第二次作业要提交什么")')
            res = await session.call_tool(
                "search_course_materials", {"query": "第二次作业要提交什么", "top_k": 3}
            )
            hits = _payload(res)
            if not isinstance(hits, list):
                hits = hits.get("result", []) if isinstance(hits, dict) else []
            print(f"    命中 {len(hits)} 条")
            if hits:
                first = hits[0]
                print(
                    f"    top1：《{first.get('title')}》 {first.get('heading')} "
                    f"score={first.get('score')}"
                )
                missing = EXPECT_SEARCH_FIELDS - set(first)
                if missing:
                    failures.append(f"search 返回缺字段：{sorted(missing)}")
            else:
                failures.append("search 没有命中任何片段（语料未导入？）")

            print("\n[4] 调用 get_document：用 search 命中的标题读正文")
            top_title = hits[0].get("title", "") if hits else ""
            res = await session.call_tool("get_document", {"title": top_title})
            is_error = bool(
                getattr(res, "isError", None) or getattr(res, "is_error", None)
            )
            doc = _payload(res)
            doc = doc if isinstance(doc, dict) else {}
            if is_error:
                failures.append(f"get_document 调用出错，标题 {top_title!r}")
                print(f"    出错：{str(doc)[:120]}")
            else:
                chunks = doc.get("chunks") or []
                n_chars = sum(len(c.get("text", "")) for c in chunks)
                print(
                    f"    标题《{doc.get('title')}》 总块 {doc.get('n_chunks')} "
                    f"本次 {doc.get('returned')} 块 / {n_chars} 字 truncated={doc.get('truncated')}"
                )
                if not chunks:
                    failures.append("get_document 返回 0 块，Agent 拿不到上下文")
                elif EXPECT_CHUNK_FIELDS - set(chunks[0]):
                    failures.append(
                        f"get_document 的 chunk 缺字段 "
                        f"{sorted(EXPECT_CHUNK_FIELDS - set(chunks[0]))}"
                    )
                elif int(doc.get("returned") or 0) != len(chunks):
                    failures.append("returned 与实际返回块数不一致，调用方无法判断是否被截断")

            print("\n[5] 调用 get_document 的「查不到」路径")
            try:
                res = await session.call_tool("get_document", {"title": "这门课根本没有的资料"})
                is_error = bool(
                    getattr(res, "isError", None) or getattr(res, "is_error", None)
                )
                if not is_error:
                    failures.append("查不到标题时不报错，Agent 会把空结果当原文")
                else:
                    print(f"    已报错（符合预期）：{_payload(res)}"[:160])
            except Exception as exc:  # 部分 SDK 版本直接抛异常而非置 isError
                print(f"    已抛错（符合预期）：{type(exc).__name__}")

            print('\n[6] 调用 ask_course_materials("第二次作业要提交什么内容")')
            res = await session.call_tool(
                "ask_course_materials", {"question": "第二次作业要提交什么内容"}
            )
            body = _payload(res)
            body = body if isinstance(body, dict) else {}
            print(
                f"    abstained={body.get('abstained')} strategy={body.get('strategy')} "
                f"citations={len(body.get('citations') or [])}"
            )
            print(f"    answer: {str(body.get('answer', ''))[:80]}")
            missing = EXPECT_ASK_FIELDS - set(body)
            if missing:
                failures.append(f"ask 返回缺字段：{sorted(missing)}")

            print("\n[7] 调用 ask_course_materials 的拒答路径")
            res = await session.call_tool("ask_course_materials", {"question": "食堂几点关门"})
            body = _payload(res)
            body = body if isinstance(body, dict) else {}
            print(f"    abstained={body.get('abstained')} reason={body.get('reason')}")
            if not body.get("abstained"):
                failures.append("无关问题没有被拒答，MCP 侧与 HTTP 侧行为不一致")

    print()
    if failures:
        print("FAIL：")
        for item in failures:
            print("  -", item)
        server_log.seek(0)
        tail = server_log.read().strip()
        if tail:
            print("\n服务端 stderr（尾部 800 字符）：")
            print(tail[-800:])
        return 1
    print("PASS：握手、工具 schema、检索 / 取全文 / 问答 / 拒答五条路径全部通过")
    server_log.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
