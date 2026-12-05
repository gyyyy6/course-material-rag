"""M4 前端状态提示：LLM 可用性必须能从接口读出来。

对应需求：顶栏那个标记要能说明「为什么当前是离线抽取模式」，
而不是只显示一个不可解释的状态；接上 key 之后又要能翻成「已接入」。
"""

from __future__ import annotations

from dataclasses import replace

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
        replace(main_module.settings, llm_api_key="sk-not-a-real-key"),
    )
    body = client.get("/api/health").json()
    assert body["llm"] is True
    assert body["llm_reason"] == ""
    assert body["llm_model"] == main_module.settings.llm_model
    # 响应里任何位置都不该出现 key 原文
    assert "sk-not-a-real-key" not in str(body)
