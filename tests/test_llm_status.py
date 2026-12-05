"""M4 前端状态提示：LLM 可用性必须能从接口读出来。

对应需求：顶栏那个标记要能说明「为什么当前是离线抽取模式」，
而不是只显示一个不可解释的状态；接上 key 之后又要能翻成「已接入」。
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import app.main as main_module


def test_health_explains_why_llm_is_off(client):
    """没配 key 时必须给出可读原因，且不泄露任何密钥内容。"""
    body = client.get("/api/health").json()
    assert body["llm"] is False
    assert "API Key" in body["llm_reason"]
    assert body["llm_model"] == ""


def test_health_reports_model_when_llm_is_on(client, monkeypatch):
    """配上 key 之后，状态翻成可用，并给出模型名（不是 key 本身）。"""
    monkeypatch.setattr(
        main_module,
        "settings",
        replace(
            main_module.settings,
            llm_api_key="sk-not-a-real-key",
            llm_model="test-model-xyz",
        ),
    )
    body = client.get("/api/health").json()
    assert body["llm"] is True
    assert body["llm_reason"] == ""
    # 断言的是 patch 进去的那个值，不是默认值——否则接口写死 "deepseek-chat" 也能过
    assert body["llm_model"] == "test-model-xyz"
    # 响应里任何位置都不该出现 key 原文
    assert "sk-not-a-real-key" not in str(body)

def test_llm_panel_has_two_hint_variants():
    """面板必须同时备好「未接入」与「已接入」两段提示。

    回归的是 review 指出的矛盾：已接入时面板还写着「去设置 CMR_LLM_API_KEY」。
    这里只守 DOM 结构，真正的显隐由 renderLlmState 切换。
    """
    html = (Path(__file__).resolve().parents[1] / "web" / "index.html").read_text(encoding="utf-8")
    assert 'id="llmHintOff"' in html
    assert 'id="llmHintOn"' in html
