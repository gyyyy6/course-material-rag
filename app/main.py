"""FastAPI 入口。路由按资源划分：documents / search / chat / trace。"""

from __future__ import annotations

import json
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Annotated

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.config import settings
from app.db import init_db, session
from app.ingest import indexer, loader
from app.obs.trace import Trace, load_trace
from app.rag import answer as answerer
from app.rag import query_rewrite, retriever


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    init_db(settings.db_path)
    yield


app = FastAPI(title="课程资料检索助手", version="0.1.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(settings.web_dir)), name="static")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    """安全响应头：防 MIME 嗅探、防被 iframe 嵌套、限制资源来源（CSP）。

    前端没有任何内联脚本/样式，所以 CSP 可以收紧到 'self'，不需要 unsafe-inline。
    """
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data:; style-src 'self'; "
        "script-src 'self'; connect-src 'self'",
    )
    return response


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")


class SearchIn(BaseModel):
    query: str = Field(min_length=1, max_length=200)
    top_k: int = Field(default=5, ge=1, le=20)
    course: str | None = Field(default=None, max_length=80)


class ChatIn(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    session_id: str | None = Field(default=None, max_length=64)
    course: str | None = Field(default=None, max_length=80)


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(settings.web_dir / "index.html")


@app.get("/api/health")
def health() -> dict:
    """健康检查同时作为「LLM 能力状态」接口：不返回任何密钥内容。"""
    enabled = settings.llm_enabled
    return {
        "ok": True,
        "llm": enabled,
        # 只说明「为什么不可用」，不暴露 key 本身；接了 key 之后这两个字段自动为空
        "llm_reason": "" if enabled else "未接入 API Key：设置 CMR_LLM_API_KEY 后重启服务即可启用",
        "llm_model": settings.llm_model if enabled else "",
    }


@app.get("/api/stats")
def stats() -> dict:
    return indexer.stats(settings)


@app.get("/api/documents")
def documents(course: str | None = None) -> dict:
    return {"items": indexer.list_documents(settings, course)}


@app.post("/api/documents", status_code=201)
async def upload(
    file: Annotated[UploadFile, File()],
    course: Annotated[str, Form()] = "",
) -> dict:
    raw = await file.read()
    try:
        result = indexer.ingest_file(file.filename or "unnamed", raw, settings, course)
    except loader.MissingDependency as exc:
        raise HTTPException(501, str(exc)) from exc
    except (loader.UnsupportedFile, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "doc_id": result.doc_id,
        "title": result.title,
        "n_chunks": result.n_chunks,
        "n_chars": result.n_chars,
        "duplicate": result.duplicate,
    }


@app.delete("/api/documents/{doc_id}")
def remove(doc_id: str) -> dict:
    if not indexer.delete_document(doc_id, settings):
        raise HTTPException(404, "资料不存在")
    return {"deleted": doc_id}


@app.post("/api/search")
def search(payload: SearchIn) -> dict:
    trace = Trace()
    with trace.step("search", query=payload.query):
        hits = retriever.search(payload.query, settings, payload.top_k, payload.course)
    trace.add("done", hits=len(hits))
    trace.save(settings)
    return {
        "query": payload.query,
        "trace_id": trace.id,
        "total_ms": trace.total_ms(),
        "items": [h.__dict__ | {"label": h.label} for h in hits],
    }


@app.post("/api/chat")
def chat(payload: ChatIn) -> dict:
    session_id = payload.session_id or uuid.uuid4().hex[:16]
    history = _history(session_id)
    trace = Trace(session_id=session_id)

    with trace.step("rewrite", question=payload.question, turns=len(history)) as st:
        rew = query_rewrite.rewrite(payload.question, history, settings)
        st.update(rew.as_dict())

    prev_ids = _last_cited_chunk_ids(session_id)
    with trace.step("retrieve", query=rew.query, course=payload.course) as st:
        hits = retriever.search(rew.query, settings, settings.top_k, payload.course)
        # 追问时把上一轮已经引用过的切片排到后面：否则改写拼上上一轮后仍命中同一段，
        # 回答会与上一轮一字不差，用户会以为"它没听懂我在追问"。
        # 只在新片段足够时才替换——全被引用过就保留原结果，避免答非所问。
        if prev_ids and hits:
            fresh = [h for h in hits if h.chunk_id not in prev_ids]
            if fresh:
                hits = fresh
                st.update(dropped_prev_turn=len(prev_ids))
        st.update(
            hits=len(hits),
            top_score=hits[0].score if hits else 0.0,
            top_doc=hits[0].title if hits else None,
        )

    with trace.step("answer", strategy="llm" if settings.llm_enabled else "extractive") as st:
        result = answerer.answer(payload.question, hits, settings)
        st.update(
            abstained=result.abstained,
            strategy=result.strategy,
            citation_ok=result.citation_ok,
            reason=result.reason,
            citations=len(result.citations),
            # 记下本轮引用到的切片，供下一轮追问去重
            chunk_ids=[c.chunk_id for c in result.citations],
        )

    _save_messages(session_id, payload.question, result.text, rew.query)
    trace.add("done", total_citations=len(result.citations))
    trace.save(settings)

    return {
        "session_id": session_id,
        "rewritten_query": rew.query,
        "rewrite_strategy": rew.strategy,
        "trace_id": trace.id,
        "total_ms": trace.total_ms(),
        **result.as_dict(),
    }


@app.get("/api/trace/{trace_id}")
def trace_detail(trace_id: str) -> dict:
    data = load_trace(trace_id, settings)
    if data is None:
        raise HTTPException(404, "trace 不存在")
    return data


def _last_cited_chunk_ids(session_id: str) -> set[str]:
    """上一轮回答引用过的切片 id（用于追问去重）。

    从 `traces` 里读本会话最近一条记录的 answer 步 `chunk_ids`；老数据没这个字段时
    返回空集，行为与之前一致。不改表结构，只复用已有的 steps JSON。
    """
    with session(settings.db_path) as conn:
        row = conn.execute(
            "SELECT steps FROM traces WHERE session_id = ?"
            " ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (session_id,),
        ).fetchone()
    if not row:
        return set()
    try:
        steps = json.loads(row["steps"])
    except (TypeError, ValueError):
        return set()
    for step in steps:
        if step.get("name") == "answer":
            return set(step.get("data", {}).get("chunk_ids") or [])
    return set()


def _history(session_id: str) -> list[dict]:
    with session(settings.db_path) as conn:
        conn.execute("INSERT OR IGNORE INTO sessions (id, created_at) VALUES (?,?)", (session_id, _now()))
        rows = conn.execute(
            # 先按倒序取最近 12 条，再在外层按正序排回来。
            # 原来是 ASC + LIMIT 12，取到的是**最早**的 12 条：一轮对话产生 2 条消息，
            # 会话超过 6 轮后 last_user 就永远是第 6 轮的问题，追问全部错位。
            "SELECT role, content FROM ("
            "  SELECT role, content, created_at, rowid AS rid FROM messages"
            "  WHERE session_id = ?"
            "  ORDER BY created_at DESC, rowid DESC LIMIT 12"
            ") ORDER BY created_at ASC, rid ASC",
            (session_id,),
        ).fetchall()
    return [{"role": r["role"], "content": r["content"]} for r in rows]


def _save_messages(session_id: str, question: str, reply: str, query_used: str) -> None:
    with session(settings.db_path) as conn:
        conn.executemany(
            "INSERT INTO messages (id, session_id, role, content, query_used, created_at)"
            " VALUES (?,?,?,?,?,?)",
            [
                (uuid.uuid4().hex, session_id, "user", question, query_used, _now()),
                (uuid.uuid4().hex, session_id, "assistant", reply, "", _now()),
            ],
        )
