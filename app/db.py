"""SQLite 存储层。

设计取舍（写进报告 §2）：课程资料以中文为主，SQLite 自带 FTS5 的分词器对中文
不友好（unicode61 无法切分连续汉字，trigram 又匹配不了 2 字词）。因此这里
自建一张倒排表 chunk_terms（中文按二元切分、英文按单词），用 char-ngram 做
候选召回，再在 Python 侧做加权打分。好处是零外部依赖、行为可解释、可测试。
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id          TEXT PRIMARY KEY,          -- 文件内容 sha256，天然去重
    title       TEXT NOT NULL,
    filename    TEXT NOT NULL,
    course      TEXT NOT NULL DEFAULT '',
    ext         TEXT NOT NULL,
    n_chars     INTEGER NOT NULL DEFAULT 0,
    n_chunks    INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chunks (
    id       TEXT PRIMARY KEY,
    doc_id   TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    seq      INTEGER NOT NULL,
    page     INTEGER,
    heading  TEXT NOT NULL DEFAULT '',
    text     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(doc_id);

CREATE TABLE IF NOT EXISTS chunk_terms (
    term     TEXT NOT NULL,
    chunk_id TEXT NOT NULL,
    tf       INTEGER NOT NULL,
    PRIMARY KEY (term, chunk_id)
);
CREATE INDEX IF NOT EXISTS idx_terms_chunk ON chunk_terms(chunk_id);

CREATE TABLE IF NOT EXISTS sessions (
    id         TEXT PRIMARY KEY,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id          TEXT PRIMARY KEY,
    session_id  TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    role        TEXT NOT NULL,            -- user / assistant
    content     TEXT NOT NULL,
    query_used  TEXT NOT NULL DEFAULT '', -- 改写后的检索查询，便于观测
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_msg_session ON messages(session_id);

CREATE TABLE IF NOT EXISTS traces (
    id         TEXT PRIMARY KEY,
    session_id TEXT,
    created_at TEXT NOT NULL,
    steps      TEXT NOT NULL              -- JSON 数组，见 app/obs/trace.py
);
CREATE INDEX IF NOT EXISTS idx_trace_session ON traces(session_id);
"""


def connect(db_path: Path | str) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(db_path: Path | str) -> None:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = connect(db_path)
    try:
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


@contextmanager
def session(db_path: Path | str) -> Iterator[sqlite3.Connection]:
    """事务上下文：正常退出提交，异常回滚。"""
    conn = connect(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
