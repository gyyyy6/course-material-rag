"""FastAPI 入口。路由按资源划分：documents / search / chat / trace。"""

from __future__ import annotations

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

    with trace.step("retrieve", query=rew.query, course=payload.course) as st:
        hits = retriever.search(rew.query, settings, settings.top_k, payload.course)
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


def _history(session_id: str) -> list[dict]:
    with session(settings.db_path) as conn:
        conn.execute("INSERT OR IGNORE INTO sessions (id, created_at) VALUES (?,?)", (session_id, _now()))
        rows = conn.execute(
            "SELECT role, content FROM messages WHERE session_id = ?"
            " ORDER BY created_at ASC, rowid ASC LIMIT 12",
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
