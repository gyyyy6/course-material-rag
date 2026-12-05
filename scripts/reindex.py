"""对已有库重算倒排，不用重新导入原始文件。

用法：
    python scripts/reindex.py [--db data/cmr.sqlite3]

为什么需要它：`indexer._write_terms` 在 2026-12-05 之后会把「文档标题」和
「章节名」也写进 `chunk_terms`。老库没有这部分词项，按课程名 / 章节名提问
会一个词都命中不了（表现为「资料库里没有检索到相关内容」）。

重算所需的信息都在库里（`documents.title`、`chunks.heading`、`chunks.text`），
所以不必让用户重新上传。脚本只清空并重建 `chunk_terms`，不动 documents 与 chunks。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings  # noqa: E402
from app.db import connect  # noqa: E402
from app.ingest.indexer import _write_terms  # noqa: E402


def reindex(db_path: Path) -> tuple[int, int]:
    conn = connect(db_path)
    before = conn.execute("SELECT COUNT(*) c FROM chunk_terms").fetchone()["c"]
    rows = conn.execute(
        "SELECT c.id, c.heading, c.text, d.title"
        " FROM chunks c JOIN documents d ON d.id = c.doc_id"
    ).fetchall()
    if not rows:
        print("[reindex] 库里没有切片，无需重建")
        return (0, 0)

    conn.execute("DELETE FROM chunk_terms")
    for r in rows:
        _write_terms(conn, r["id"], r["text"], heading=r["heading"] or "", title=r["title"] or "")
    conn.commit()
    after = conn.execute("SELECT COUNT(*) c FROM chunk_terms").fetchone()["c"]
    return (before, after)


def main() -> int:
    parser = argparse.ArgumentParser(description="重算倒排（补标题与章节名词项）")
    parser.add_argument("--db", default=None, help="数据库路径，默认取 settings.db_path")
    args = parser.parse_args()

    db_path = Path(args.db) if args.db else settings.db_path
    if not db_path.exists():
        print(f"[reindex] 找不到数据库：{db_path}", file=sys.stderr)
        return 1

    before, after = reindex(db_path)
    if before or after:
        print(f"[reindex] {db_path}")
        print(f"  词项条数 {before} -> {after}（新增标题与章节名贡献的词项）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
