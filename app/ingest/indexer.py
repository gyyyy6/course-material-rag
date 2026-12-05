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
            _write_terms(conn, chunk_id, chunk.text, heading=chunk.heading, title=title)
    return IngestResult(doc_id, title, len(chunks), n_chars, duplicate=False)


def _write_terms(
    conn: sqlite3.Connection,
    chunk_id: str,
    text: str,
    heading: str = "",
    title: str = "",
) -> None:
    """写倒排：正文按实际词频，标题与章节名只登记「出现过」。

    标题和章节名是内容的**结构标签**，不是正文。不索引它们，按课程名
    （「数据库系统」）或章节名（「多表连接」）提问会一个词都命不中——
    这类用法 PRD 里明确支持，而它们往往只出现在文件名与标题行，
    正文里一次都不写。

    但也不能按正文的 tf 计：标题词会在每个切片里都被数一遍，重复计入密度项，
    把「这段真的在讲这件事」压成「这段提到过标题」。所以这里只登记一次（tf=1），
    且不覆盖正文已有的词频。

    已知副作用：同一文档的每个切片都登记了同一组标题词，跨切片会因此同分，
    排序退化为取 seq 最小的那块（「人工智能导论复习要点」三块同为 0.8228）。
    要消除得把标题词折价或只登记到 seq=0，会动打分公式，见报告 5.7。
    """
    counts = term_counts(text)
    for field in (heading, title):
        if not field:
            continue
        for term in term_counts(field):
            if term not in counts:
                counts[term] = 1
    rows = [(term, chunk_id, tf) for term, tf in counts.items()]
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
