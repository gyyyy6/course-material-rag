"""检索、多轮改写、拒答与 trace。"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.rag.terms import is_followup, query_terms

FIXTURES = Path(__file__).parent / "fixtures"


def test_search_returns_citation_fields(client, se_doc):
    res = client.post("/api/search", json={"query": "第二次作业提交什么"})
    assert res.status_code == 200
    body = res.json()
    assert body["items"], "应至少命中一段"
    top = body["items"][0]
    for key in ("doc_id", "title", "chunk_id", "snippet", "score", "label"):
        assert key in top
    assert "作业" in top["snippet"] or "提交" in top["snippet"]
    assert 0 < top["score"] <= 1


def test_search_two_char_chinese_query(client, se_doc):
    """中文二元切分下，「作业」只有一个词项，也必须能召回。"""
    items = client.post("/api/search", json={"query": "作业"}).json()["items"]
    assert items
    assert any("作业" in it["snippet"] for it in items)


def test_search_respects_course_filter(client, two_docs):
    q = "提交"
    all_hits = client.post("/api/search", json={"query": q, "top_k": 10}).json()["items"]
    assert {h["title"] for h in all_hits} == {"软件工程课程说明", "数据库实验一"}
    only_db = client.post("/api/search", json={"query": q, "course": "数据库系统"}).json()["items"]
    assert only_db
    assert all(h["title"] == "数据库实验一" for h in only_db)


def test_search_out_of_range_top_k_rejected(client, se_doc):
    assert client.post("/api/search", json={"query": "作业", "top_k": 99}).status_code == 422


def test_search_keeps_cross_page_chunks(client):
    """跨页的相邻切片内容并不重叠，不能被去重逻辑当重复丢掉。

    PR #8 把 seq 改成按文档全局重编号后，页 1 末块与页 2 首块的 seq 只差 1，
    旧判重条件「同文档 + seq 相邻」会把第 1 页整块丢掉（Issue #9）。
    """
    raw = (FIXTURES / "two_pages.pdf").read_bytes()
    res = client.post(
        "/api/documents",
        files={"file": ("课程说明.pdf", raw, "application/pdf")},
        data={"course": "软件工程"},
    )
    assert res.status_code == 201, res.text

    items = client.post("/api/search", json={"query": "提交 评分标准", "top_k": 5}).json()["items"]
    pages = sorted({it["page"] for it in items if it["page"]})
    assert pages == [1, 2], f"跨页切片被误判为重复丢掉，实际只回第 {pages} 页"


def test_chat_answers_with_citations(client, se_doc):
    res = client.post("/api/chat", json={"question": "第二次作业要提交哪些内容？"})
    body = res.json()
    assert res.status_code == 200
    assert body["abstained"] is False
    assert body["citations"], "非拒答回答必须带来源"
    assert body["citations"][0]["title"] == "软件工程课程说明"
    assert body["session_id"]


def test_chat_abstains_on_unrelated_question(client, se_doc):
    """核心扩展行为：资料里没有的东西必须拒答，而不是编。"""
    body = client.post("/api/chat", json={"question": "量子退相干的特征时间是多少"}).json()
    assert body["abstained"] is True
    assert body["reason"] == "zero_hit"
    assert "资料" in body["answer"]


def test_chat_abstains_when_all_documents_empty(client):
    body = client.post("/api/chat", json={"question": "第二次作业什么时候交"}).json()
    assert body["abstained"] is True
    assert body["citations"] == []


def test_partial_term_overlap_still_abstains(client):
    """回归：查询里有个别词能匹配，不能因此把无关问题当成有证据。

    曾经的 bug：idf 只对「语料里出现过的词」求和，未登录词被忽略，导致
    「量子计算机的退相干时间」只靠一个「计算」就拿到了接近满分的 coverage。
    """
    client.post(
        "/api/documents",
        files={"file": ("实验补充.md", "# 实验补充\n计算平均值时需排除异常值。\n".encode(), "text/markdown")},
    )
    body = client.post("/api/chat", json={"question": "量子计算机的退相干时间是多少"}).json()
    assert body["abstained"] is True
    assert body["reason"] in {"zero_hit", "low_score"}


def test_followup_question_is_rewritten_with_history(client, se_doc):
    first = client.post("/api/chat", json={"question": "第二次作业的提交要求是什么"}).json()
    sid = first["session_id"]

    second = client.post("/api/chat", json={"question": "那它占多少分？", "session_id": sid}).json()
    assert second["session_id"] == sid
    assert second["rewrite_strategy"] in {"rule", "llm"}
    assert "作业" in second["rewritten_query"], "改写后应带上上一轮的主题词"
    assert second["abstained"] is False


def test_trace_records_pipeline_steps(client, se_doc):
    body = client.post("/api/chat", json={"question": "期末项目占总评多少分"}).json()
    trace = client.get(f"/api/trace/{body['trace_id']}").json()
    names = [s["name"] for s in trace["steps"]]
    assert names[:3] == ["rewrite", "retrieve", "answer"]
    retrieve = next(s for s in trace["steps"] if s["name"] == "retrieve")
    assert retrieve["data"]["hits"] >= 1
    assert retrieve["data"]["top_score"] > 0


def test_trace_not_found(client):
    assert client.get("/api/trace/deadbeef").status_code == 404


def test_health_reports_llm_off(client):
    body = client.get("/api/health").json()
    assert body["ok"] is True
    assert body["llm"] is False


@pytest.mark.parametrize(
    "question,expected",
    [("那它占多少分？", True), ("还有呢", True), ("第二次作业的提交要求是什么", False)],
)
def test_is_followup_heuristic(question, expected):
    assert is_followup(question) is expected


def test_query_terms_drop_stopwords():
    terms = query_terms("请问作业提交是什么要求")
    assert "请问" not in terms
    assert "什么" not in terms
    assert "作业" in terms


def test_title_signal_outweighs_noise_bigrams(client, two_docs):
    """标题命中的文档要排第一，不能被分词噪声稀释。

    短问句里天然产生大量跨词二元组（「个表」「么连」「统中」），它们全局
    df=0 却因 df 兜底拿到最高权重。「数据库系统怎么连接两个表」在修复前
    top1 是《数据结构-课程说明》（只靠「数据」「两个」两个泛词），正确文档
    排第二且分数低于拒答阈值。
    """
    res = client.post("/api/search", json={"query": "数据库系统怎么连接两个表", "top_k": 3})
    assert res.status_code == 200
    items = res.json()["items"]
    assert items, "噪声词多的问句不应一个候选都召回不到"
    assert items[0]["title"] == "数据库实验一", f"top1 应为标题命中的文档，实际 {items[0]['title']}"
