"""M3 体验修复的回归用例（4 条）。

对应 4 处改动：
1. `main.py` 的 `_history` 改为取「最近」12 条，否则会话超过 6 轮后追问会绑到早期问题；
2. `answer.py` 的引用按 top1 得分的 40% 过滤，避免引用里混入无关文档；
3. `answer.py` 的抽取式正文清洗 Markdown 表格，避免 `| 项 | 说明 |` 直出；
4. `answer.py` 的 LLM 引用校验失败后重试一次，区分「不会标号」与「这次忘了标」。
"""

from __future__ import annotations

from dataclasses import replace

import app.main as main_module
from app.rag import llm
from app.rag.answer import _plain_snippet


def test_history_keeps_latest_messages(client, se_doc):
    """会话超过 6 轮后，追问必须绑定**最近一轮**的问题。

    旧实现 `ORDER BY created_at ASC LIMIT 12` 取的是最早的 12 条消息，
    一轮对话产生 2 条，所以第 7 轮起 last_user 永远是第 6 轮的问题。
    """
    questions = [
        "第二次作业要提交什么内容",
        "评分标准里有哪些维度",
        "报告要写多少页",
        "答辩要几个人",
        "逾期怎么扣分",
        "源码要在哪跑通",
        "只放录屏会怎样",
    ]
    session_id = None
    for question in questions:
        session_id = client.post(
            "/api/chat", json={"question": question, "session_id": session_id}
        ).json()["session_id"]

    body = client.post(
        "/api/chat", json={"question": "那它要多久", "session_id": session_id}
    ).json()

    assert body["rewrite_strategy"] in {"rule", "llm"}
    assert questions[-1] in body["rewritten_query"], "追问应拼上第 7 轮，而不是更早的问题"
    assert questions[0] not in body["rewritten_query"], "不应拼上第 1 轮"


def test_citations_drop_low_relevance(client, two_docs):
    """引用只保留与 top1 同量级的片段，避免无关文档进入引用列表。"""
    body = client.post("/api/chat", json={"question": "实验提交要交哪些内容"}).json()
    assert body["citations"], "非拒答回答必须带引用"
    scores = [c["score"] for c in body["citations"]]
    top = max(scores)
    assert all(s >= top * 0.4 - 1e-9 for s in scores), f"存在相关度过低的引用：{scores}"
    assert len(scores) <= 5


def test_plain_snippet_strips_markdown_table():
    """抽取式正文不再直出 Markdown 表格源码（含被压成一行的表格）。"""
    inline = "提交要求如下：| 项 | 要求 ||---|---|| 报告 | 15 页 || 源码 | 可运行 |以上。"
    out = _plain_snippet(inline)
    assert "---" not in out
    assert "报告" in out and "15 页" in out
    assert "||" not in out

    multiline = "提交要求如下：\n| 项 | 要求 |\n| --- | --- |\n| 报告 | 15 页 |\n以上。"
    out2 = _plain_snippet(multiline)
    assert "---" not in out2
    assert "报告" in out2


def test_trace_records_cited_chunk_ids_for_next_turn(client, se_doc):
    """本轮引用的 chunk_ids 要写进 trace，下一轮追问才能据此去重。

    （追问去重的效果依赖库里还有"没被引用过"的片段；这里验证的是机制：
    写进去了、下一轮读得出来，效果在真实库上用 run 验证。）
    """
    from app.main import _last_cited_chunk_ids

    body = client.post("/api/chat", json={"question": "第二次作业是什么"}).json()
    trace = client.get(f"/api/trace/{body['trace_id']}").json()
    answer_step = next(s for s in trace["steps"] if s["name"] == "answer")
    ids = answer_step["data"].get("chunk_ids")
    assert ids, "answer 步应记录本轮引用的 chunk_ids"
    assert len(ids) == len(body["citations"])
    assert _last_cited_chunk_ids(body["session_id"]) == set(ids)


def test_llm_citation_retry_then_pass(client, se_doc, monkeypatch):
    calls = {"n": 0}

    def fake(messages, settings, temperature=0.2):
        calls["n"] += 1
        if calls["n"] == 1:
            return "这门课要求提交源码与报告"  # 无编号
        return "这门课要求提交源码与报告 [1]"

    monkeypatch.setattr(
        main_module, "settings", replace(main_module.settings, llm_api_key="test-key")
    )
    monkeypatch.setattr("app.rag.llm.chat", fake)

    body = client.post("/api/chat", json={"question": "第二次作业要提交什么内容"}).json()

    assert calls["n"] == 2, "应重试一次"
    assert body["strategy"] == "llm"
    assert body["citation_ok"] is True
    assert any("重试后通过" in n for n in body["notes"])
