"""建索引：解析 -> 切片 -> 写 documents/chunks/chunk_terms。"""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from app.config import Settings
from app.db import session
from app.ingest import loader
from app.ingest.chunker import chunk_text
from app.rag.terms import term_counts


@dataclass
class IngestResult:
    doc_id: str
    title: str
    n_chunks: int
    n_chars: int
    duplicate: bool


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _title_from(filename: str) -> str:
    return Path(filename).stem.strip() or filename


def ingest_file(
    filename: str,
    raw: bytes,
    settings: Settings,
    course: str = "",
) -> IngestResult:
    name = loader.safe_filename(filename)
    if len(raw) > settings.max_upload_bytes:
        raise ValueError(f"文件超过上限 {settings.max_upload_bytes // (1024 * 1024)} MB")

    doc_id = hashlib.sha256(raw).hexdigest()[:32]
    with session(settings.db_path) as conn:
        row = conn.execute(
            "SELECT title, n_chunks, n_chars FROM documents WHERE id = ?", (doc_id,)
        ).fetchone()
        if row:
            return IngestResult(doc_id, row["title"], row["n_chunks"], row["n_chars"], duplicate=True)

    pages = loader.load(name, raw)
    chunks = []
    for page in pages:
        for chunk in chunk_text(page.text, settings.chunk_size, settings.chunk_overlap, page.page):
            # 按页切片时每页都从 seq=0 开始，跨页会撞 chunk_id（doc:0 重复）
            # 这里按文档全局重编号，保证 chunk_id 唯一
            chunk.seq = len(chunks)
            chunks.append(chunk)
    if not chunks:
        raise loader.UnsupportedFile("切片结果为空，请检查文件内容")

    n_chars = sum(len(p.text) for p in pages)
    title = _title_from(name)
    with session(settings.db_path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, filename, course, ext, n_chars, n_chunks, created_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (doc_id, title, name, course.strip(), Path(name).suffix.lower(), n_chars, len(chunks), _now()),
        )
        for chunk in chunks:
            chunk_id = f"{doc_id}:{chunk.seq}"
            conn.execute(
                "INSERT INTO chunks (id, doc_id, seq, page, heading, text) VALUES (?,?,?,?,?,?)",
                (chunk_id, doc_id, chunk.seq, chunk.page, chunk.heading, chunk.text),
            )
            _write_terms(conn, chunk_id, chunk.text)
    return IngestResult(doc_id, title, len(chunks), n_chars, duplicate=False)


def _write_terms(conn: sqlite3.Connection, chunk_id: str, text: str) -> None:
    rows = [(term, chunk_id, tf) for term, tf in term_counts(text).items()]
    conn.executemany("INSERT OR REPLACE INTO chunk_terms (term, chunk_id, tf) VALUES (?,?,?)", rows)


def delete_document(doc_id: str, settings: Settings) -> bool:
    with session(settings.db_path) as conn:
        ids = [r["id"] for r in conn.execute("SELECT id FROM chunks WHERE doc_id = ?", (doc_id,))]
        if not ids:
            exists = conn.execute("SELECT 1 FROM documents WHERE id = ?", (doc_id,)).fetchone()
            if not exists:
                return False
        conn.executemany("DELETE FROM chunk_terms WHERE chunk_id = ?", [(cid,) for cid in ids])
        conn.execute("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))
        conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
    return True


def list_documents(settings: Settings, course: str | None = None) -> list[dict]:
    sql = "SELECT id, title, filename, course, ext, n_chars, n_chunks, created_at FROM documents"
    params: tuple = ()
    if course:
        sql += " WHERE course = ?"
        params = (course,)
    sql += " ORDER BY created_at DESC, title ASC"
    with session(settings.db_path) as conn:
        return [dict(r) for r in conn.execute(sql, params)]


def stats(settings: Settings) -> dict:
    with session(settings.db_path) as conn:
        docs = conn.execute("SELECT COUNT(*) c, COALESCE(SUM(n_chunks),0) k FROM documents").fetchone()
        terms = conn.execute("SELECT COUNT(*) c FROM chunk_terms").fetchone()
        courses = conn.execute(
            "SELECT course, COUNT(*) c FROM documents GROUP BY course ORDER BY c DESC"
        ).fetchall()
    return {
        "documents": docs["c"],
        "chunks": docs["k"],
        "terms": terms["c"],
        "courses": [{"course": r["course"] or "未归类", "count": r["c"]} for r in courses],
    }
