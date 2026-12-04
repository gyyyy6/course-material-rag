"""引用可点开率：回答里的每个编号都要能落到真实片段上（PRD §7）。"""

from __future__ import annotations

import pytest

from app.config import settings
from app.rag.answer import _check_citations
from app.rag.citation_audit import audit


@pytest.fixture()
def answered(client, se_doc):
    body = client.post("/api/chat", json={"question": "第二次作业要提交哪些内容？"}).json()
    assert body["abstained"] is False
    assert body["citations"], "非拒答回答必须带引用"
    return body


def test_extractive_citations_are_all_resolvable(answered):
    """抽取式回答的每条引用都能在库里查到对应切片，且片段是原文子串。"""
    assert audit(answered["answer"], answered["citations"], settings.db_path) == []


def test_audit_flags_out_of_range_index(answered):
    text = answered["answer"] + "\n补充一句结论 [9]"
    problems = audit(text, answered["citations"], settings.db_path)
    assert any("越界" in p for p in problems), problems


def test_audit_flags_zero_index(answered):
    """[0] 是最容易漏的越界：只判 max 的话它正好混过去。"""
    problems = audit("[0] 这条引用不存在", answered["citations"], settings.db_path)
    assert any("非法编号" in p for p in problems), problems


def test_audit_flags_missing_chunk(answered):
    broken = [dict(answered["citations"][0], chunk_id="no-such-chunk:0")]
    problems = audit(answered["answer"], broken, settings.db_path)
    assert any("不存在" in p for p in problems), problems


def test_audit_flags_mismatched_title(answered):
    """接口里的书名与库里不一致时，前端点开的是另一份文档，等于点错了。"""
    broken = [dict(answered["citations"][0], title="另一份不存在的资料")]
    problems = audit(answered["answer"], broken, settings.db_path)
    assert any("title" in p for p in problems), problems


def test_audit_flags_tampered_snippet(answered):
    """片段被改写（哪怕只是删几个字）就不再是原文，用户点开看到的不是资料里的话。"""
    broken = [dict(answered["citations"][0], snippet="这段话在原文里根本不存在")]
    problems = audit(answered["answer"], broken, settings.db_path)
    assert any("对不上" in p for p in problems), problems


def test_audit_accepts_empty_citations_for_abstain():
    """零命中拒答时既没有正文编号也没有引用，审计应判为通过。"""
    assert audit("资料库里没有检索到相关内容。", [], "unused.sqlite3") == []


def test_check_citations_rejects_zero_index():
    """LLM 引用校验的已知漏洞：[0] 能通过 max 检查。"""
    ok, why = _check_citations("[0] 结论", 3)
    assert ok is False
    assert "0" in why
