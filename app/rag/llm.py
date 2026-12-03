"""可选 LLM 客户端（OpenAI 兼容协议），仅用标准库，避免额外依赖。

未配置 CMR_LLM_API_KEY 时系统自动退化为抽取式回答，保证任何机器上都能跑通、
也能在没有网络/额度时复现演示。这是刻意的降级设计，不是缺失功能。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from app.config import Settings


class LLMError(RuntimeError):
    """调用失败（网络、额度、返回格式）。调用方应降级而不是 500。"""


class LLMNotConfigured(LLMError):
    """未配置密钥。"""


def chat(messages: list[dict], settings: Settings, temperature: float = 0.2) -> str:
    if not settings.llm_enabled:
        raise LLMNotConfigured("未配置 CMR_LLM_API_KEY")
    payload = json.dumps(
        {"model": settings.llm_model, "messages": messages, "temperature": temperature},
        ensure_ascii=False,
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{settings.llm_base_url.rstrip('/')}/chat/completions",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {settings.llm_api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=settings.llm_timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        raise LLMError(f"LLM 调用失败：{exc}") from exc
    try:
        return body["choices"][0]["message"]["content"].strip()
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMError("LLM 返回结构不符合预期") from exc
