"""资料导入与切片。"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.ingest import loader
from app.ingest.chunker import chunk_text
from conftest import SAMPLE_SE

FIXTURES = Path(__file__).parent / "fixtures"


def test_upload_creates_document_and_chunks(client, se_doc):
    assert se_doc["n_chunks"] >= 2
    assert se_doc["n_chars"] > 100
    assert se_doc["duplicate"] is False

    docs = client.get("/api/documents").json()["items"]
    assert len(docs) == 1
    assert docs[0]["title"] == "软件工程课程说明"
    assert docs[0]["course"] == "软件工程"


def test_same_content_is_deduplicated(client, se_doc):
    res = client.post(
        "/api/documents",
        files={"file": ("换个名字.md", SAMPLE_SE.encode("utf-8"), "text/markdown")},
        data={"course": "软件工程"},
    )
    assert res.status_code == 201
    assert res.json()["duplicate"] is True
    assert res.json()["doc_id"] == se_doc["doc_id"]
    assert len(client.get("/api/documents").json()["items"]) == 1


def test_unsupported_extension_rejected(client):
    res = client.post(
        "/api/documents",
        files={"file": ("payload.exe", b"MZ\x90\x00", "application/octet-stream")},
    )
    assert res.status_code == 400
    assert "不支持" in res.json()["detail"]


def test_empty_file_rejected(client):
    res = client.post("/api/documents", files={"file": ("空.md", b"", "text/markdown")})
    assert res.status_code == 400


def test_delete_document(client, se_doc):
    assert client.delete(f"/api/documents/{se_doc['doc_id']}").status_code == 200
    assert client.get("/api/documents").json()["items"] == []
    assert client.delete(f"/api/documents/{se_doc['doc_id']}").status_code == 404
    # 切片与倒排索引应一并清理，不能留下孤儿行
    assert client.get("/api/stats").json()["terms"] == 0


def test_safe_filename_blocks_traversal():
    assert loader.safe_filename("../../etc/passwd") == "passwd"
    assert loader.safe_filename(r"C:\Windows\system.ini") == "system.ini"
    assert loader.safe_filename("   ") == "unnamed"


def test_chunk_text_keeps_heading_and_overlap():
    text = "## 作业安排\n" + "这是第一句话。" * 40 + "\n" + "这是第二段内容。" * 40
    chunks = chunk_text(text, size=120, overlap=30, page=3)
    assert len(chunks) >= 2
    assert all(c.page == 3 for c in chunks)
    assert chunks[0].heading == "作业安排"


@pytest.mark.parametrize("size,overlap", [(100, 100), (100, -1), (0, 0)])
def test_chunk_text_rejects_bad_params(size, overlap):
    with pytest.raises(ValueError):
        chunk_text("内容", size=size, overlap=overlap)


def test_chunk_text_hard_splits_unpunctuated_paragraph():
    """没有标点的长段落必须按字符硬切，不能产出超长巨块。"""
    text = "课程资料" * 600  # 2400 字，全无句号
    chunks = chunk_text(text, size=400, overlap=80)
    assert len(chunks) >= 5
    assert max(len(c.text) for c in chunks) <= 400
    # 硬切窗口之间要有重叠，避免答案正好落在切缝上被切开
    assert all(a.text[-40:] in b.text[:120] for a, b in zip(chunks, chunks[1:], strict=False))


def test_chunk_text_long_paragraph_keeps_following_sentence():
    """硬切之后，后续正常句子不能被吞掉或错位。"""
    text = "无标点长文" * 200 + "。\n课程资料检索助手的提交截止时间在第十七周。"
    chunks = chunk_text(text, size=300, overlap=50)
    tail = "".join(c.text for c in chunks)
    assert "课程资料检索助手的提交截止时间在第十七周" in tail
    assert len(chunks[-1].text) <= 300


def test_pdf_page_number_reaches_citation(client):
    """PDF 的页码要一路传到引用里，否则「第几页」就是假的。"""
    raw = (FIXTURES / "two_pages.pdf").read_bytes()
    res = client.post(
        "/api/documents",
        files={"file": ("课程说明.pdf", raw, "application/pdf")},
        data={"course": "软件工程"},
    )
    assert res.status_code == 201, res.text
    assert res.json()["n_chunks"] >= 2

    body = client.post("/api/chat", json={"question": "期末综合项目占总评多少分"}).json()
    assert body["abstained"] is False
    citation = body["citations"][0]
    assert citation["page"] == 2, f"页码应为 2，实际 {citation['page']}"
    # 人看到的出处串也要带页码，不能只在结构化字段里有
    assert "第2页" in body["answer"]
