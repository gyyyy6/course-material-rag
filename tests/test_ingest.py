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


def _long_unpunctuated(n: int = 600) -> str:
    """非周期性的无标点长文。

    原来用 `"课程资料" * 600`，周期只有 4 个字，任何 40 字子串都会在别处重复出现，
    于是 `a.text[-40:] in b.text[:120]` 这种子串断言即使 overlap 真丢了也能通过
    （实测 overlap=0 时断言仍然 True）。这里换成递增编号，只有真正重叠才会对上。
    """
    return "".join(f"第{i}段" for i in range(n))


def test_chunk_text_hard_splits_unpunctuated_paragraph():
    """没有标点的长段落必须按字符硬切，不能产出超长巨块。"""
    text = _long_unpunctuated()
    chunks = chunk_text(text, size=400, overlap=80)
    assert len(chunks) >= 5
    assert max(len(c.text) for c in chunks) <= 400


def test_chunk_text_hard_split_overlap_is_exact():
    """相邻硬切块之间必须保留完整 overlap（精确相等，不用子串糊过去）。"""
    text = _long_unpunctuated()
    chunks = chunk_text(text, size=400, overlap=80)
    for a, b in zip(chunks, chunks[1:], strict=False):
        assert a.text[-80:] == b.text[:80], "相邻硬切块丢了 overlap"
    # 拼回去能还原原文，说明既没吞字也没错位
    assert chunks[0].text + "".join(c.text[80:] for c in chunks[1:]) == text


def test_chunk_text_hard_split_keeps_overlap_with_previous_chunk():
    """硬切块要与上一块正常切片重叠，不能因为 flush 把 tail 清掉就断了。"""
    head = "开头一句。" * 10
    chunks = chunk_text(head + _long_unpunctuated(400), size=400, overlap=80)
    assert len(chunks) >= 2
    assert chunks[1].text.startswith(chunks[0].text), "硬切首块没有带上上一块的尾部"


def test_chunk_text_hard_split_has_no_redundant_tail_chunk():
    """最后一窗已覆盖到句末就停，不能多出一块被前一块完全包含的内容。

    1000 字 + size=400/overlap=80 时，旧实现按 range(0, n, 320) 切出
    400/400/360/**40**，最后 40 字整块被前一块覆盖。
    """
    chunks = chunk_text(_long_unpunctuated(600)[:1000], size=400, overlap=80)
    for prev, cur in zip(chunks, chunks[1:], strict=False):
        assert cur.text not in prev.text, "出现被前一块完全覆盖的冗余切片"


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


def test_indexes_document_title_terms(client, se_doc):
    """文档标题里的词必须进倒排。

    用户的常见问法是「软件工程课程说明里说了什么」，而课程名往往只出现在
    文件名与 H1 标题行，正文里一次都不写。标题不进倒排，这类提问会一个词
    都命不中，表现为「资料库里没有检索到相关内容」。
    """
    from app.config import settings
    from app.db import session

    # 用 session() 而不是 with connect()：后者只管事务不管关闭，
    # Windows 下下一个用例删临时库会 PermissionError
    with session(settings.db_path) as conn:
        n = conn.execute(
            "SELECT COUNT(DISTINCT chunk_id) c FROM chunk_terms WHERE term = '软件'"
        ).fetchone()["c"]
    assert n > 0, "标题「软件工程课程说明」的 bigram「软件」没有进倒排"
    assert "软件" not in SAMPLE_SE.split("\n", 1)[1], "样例正文不应含该词，否则测不出标题贡献"


def test_indexes_chunk_heading_terms(client, se_doc):
    """章节名（heading）里的词也要进倒排，否则按小节名提问同样落空。"""
    from app.config import settings
    from app.db import session

    with session(settings.db_path) as conn:
        n = conn.execute(
            "SELECT COUNT(DISTINCT chunk_id) c FROM chunk_terms WHERE term = '评分'"
        ).fetchone()["c"]
    assert n > 0, "章节名「评分标准」的 bigram「评分」没有进倒排"


def test_search_by_course_name_returns_that_document(client, se_doc):
    """按课程名提问要能召回对应资料，这是 PRD 明确支持的用法。"""
    res = client.post("/api/search", json={"query": "软件工程课程说明", "top_k": 3})
    assert res.status_code == 200
    items = res.json()["items"]
    assert items, "按课程名检索不到任何内容"
    assert items[0]["title"] == "软件工程课程说明"
