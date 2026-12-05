"""M3：LLM 路径（改写 / 生成 / 引用校验降级 / 失败降级 / 模型拒答）。

这些用例不访问网络：`llm.chat` 被 monkeypatch 成固定桩。
之所以要单独一组，是因为 `conftest.py` 把 `CMR_LLM_API_KEY` 固定为空，
其余用例全跑在「无 LLM」路径上——LLM 分支此前一条测试都没有。
"""

from __future__ import annotations

from dataclasses import replace

import app.main as main_module
from app.rag import llm


def _enable_llm(monkeypatch, reply):
    """把 main 模块的 settings 换成「已配置 key」的副本，并把 llm.chat 换成桩。

    Settings 是 frozen dataclass，不能改属性，只能整体替换模块级引用
    （与 tests/test_security.py 里修改 max_upload_bytes 的做法一致）。
    """
    monkeypatch.setattr(
        main_module, "settings", replace(main_module.settings, llm_api_key="test-key")
    )
    monkeypatch.setattr("app.rag.llm.chat", reply)


def _fake_chat(rewrite_reply: str, answer_reply: str):
    """按提示词特征分流：改写 prompt 与回答 prompt 各有一个可识别的字符串。"""

    def fake(messages, settings, temperature=0.2):
        prompt = messages[0]["content"]
        return rewrite_reply if "查询改写器" in prompt else answer_reply

    return fake


def _two_turns(client):
    """第一轮完整问句 + 第二轮指代型追问，返回两轮响应体。"""
    first = client.post("/api/chat", json={"question": "第二次作业要提交什么内容"}).json()
    second = client.post(
        "/api/chat", json={"question": "那它占多少分？", "session_id": first["session_id"]}
    ).json()
    return first, second


def _rewrite_step(client, trace_id: str) -> dict:
    trace = client.get(f"/api/trace/{trace_id}").json()
    return next(s for s in trace["steps"] if s["name"] == "rewrite")


def test_rewrite_llm_path_marks_strategy(client, se_doc, monkeypatch):
    """配了 key、模型确实改写了 → strategy=llm，且 trace 记录提示词版本。"""
    _enable_llm(monkeypatch, _fake_chat("第二次作业 评分标准", "源码与报告 [1]"))
    _, second = _two_turns(client)

    assert second["rewrite_strategy"] == "llm"
    assert second["rewritten_query"] == "第二次作业 评分标准"
    assert _rewrite_step(client, second["trace_id"])["data"]["prompt_version"] == "rewrite-v1"


def test_rewrite_llm_no_change_keeps_decision_in_trace(client, se_doc, monkeypatch):
    """回归：模型判定「无需改写」时，判定结果必须留在 trace 里。

    退化成 rule 本身是合理行为（把碎片查询直接拿去检索更糟），但此前是**静默**退化：
    note 与「没配 key」时一模一样，trace 里看不出 LLM 参与过，A/B 对比会把 llm 算低。
    """
    _enable_llm(monkeypatch, _fake_chat("那它占多少分？", "源码与报告 [1]"))
    _, second = _two_turns(client)

    assert second["rewrite_strategy"] == "rule"
    assert "作业" in second["rewritten_query"], "回退后仍应带上上一轮主题词"
    assert "LLM 判定无需改写" in _rewrite_step(client, second["trace_id"])["data"]["note"]


def test_answer_llm_without_citation_degrades(client, se_doc, monkeypatch):
    """引用校验兜底：模型答案没有 [n] → 判不可信，降级抽取式并记 reason。"""
    _enable_llm(monkeypatch, _fake_chat("x", "这门课要求提交源码和报告"))
    body = client.post("/api/chat", json={"question": "第二次作业要提交什么内容"}).json()

    assert body["strategy"] == "extractive"
    assert body["citation_ok"] is False
    assert body["reason"] == "citation_rejected"
    assert body["abstained"] is False
    assert body["notes"], "降级原因必须进 notes，否则 trace 里查不到当时发生了什么"


def test_answer_llm_error_degrades_to_extractive(client, se_doc, monkeypatch):
    """额度/网络失败必须降级，不能 500——无网也能演示的前提。"""

    def boom(*args, **kwargs):
        raise llm.LLMError("模拟超时")

    _enable_llm(monkeypatch, boom)
    body = client.post("/api/chat", json={"question": "第二次作业要提交什么内容"}).json()

    assert body["strategy"] == "extractive"
    assert body["reason"] == "llm_unavailable"
    assert body["abstained"] is False
    assert body["citations"]


def test_answer_llm_model_abstain(client, se_doc, monkeypatch):
    """模型自己判断片段不足 → 拒答，但把最接近的片段回显给人判断。"""
    _enable_llm(monkeypatch, _fake_chat("x", "资料不足"))
    body = client.post("/api/chat", json={"question": "第二次作业要提交什么内容"}).json()

    assert body["abstained"] is True
    assert body["reason"] == "model_abstain"
    assert body["strategy"] == "llm"
    assert body["citations"], "拒答时仍应回显最接近的片段"
