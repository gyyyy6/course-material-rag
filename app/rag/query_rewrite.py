"""多轮追问的查询改写（扩展功能的第一环）。

问题：学生真实提问是连续的——「第二次作业什么时候交？」接着问「那它占多少分？」。
第二句脱离上下文没有任何检索价值，直接拿去检索必然召回一堆无关内容。
所以检索前先把「当前问题」改写成「可独立检索的查询」。

三级策略，逐级降级：
1. 未开启 LLM 或用例不需要改写 -> 原样透传（passthrough）
2. 判定为追问（指代词开头/过短） -> 规则拼接上一轮查询（rule）
3. 配置了 LLM -> 让模型结合历史生成独立查询（llm），失败则退回 2
"""

from __future__ import annotations

from dataclasses import dataclass

from app.config import Settings
from app.rag import llm
from app.rag.terms import is_followup

REWRITE_PROMPT = """你是检索系统的查询改写器。根据对话历史，把用户的最新提问改写成一句可以独立检索的查询。
要求：
- 补全指代词（那、它、这个）指向的具体对象
- 保留课程名、章节名、编号等关键限定词
- 只输出改写后的查询本身，不要解释，不要引号
- 若最新提问本身已完整，原样输出

对话历史：
{history}

最新提问：{question}
改写结果："""


@dataclass
class RewriteResult:
    query: str
    strategy: str
    note: str = ""

    def as_dict(self) -> dict:
        return {"query": self.query, "strategy": self.strategy, "note": self.note}


def rewrite(question: str, history: list[dict], settings: Settings) -> RewriteResult:
    question = question.strip()
    last_user = next((m["content"] for m in reversed(history) if m.get("role") == "user"), "")

    needs_rewrite = bool(last_user) and is_followup(question)
    if not needs_rewrite:
        return RewriteResult(question, "passthrough")

    if settings.llm_enabled:
        dialog = "\n".join(f"{m['role']}: {m['content']}" for m in history[-6:])
        try:
            out = llm.chat(
                [{"role": "user", "content": REWRITE_PROMPT.format(history=dialog, question=question)}],
                settings,
                temperature=0.0,
            )
            cleaned = out.strip().strip('"“” ')
            if 0 < len(cleaned) <= 120 and cleaned != question:
                return RewriteResult(cleaned, "llm", "模型结合历史补全了指代")
        except llm.LLMError as exc:
            fallback = f"{last_user} {question}"
            return RewriteResult(fallback, "rule", f"LLM 改写失败已降级：{exc}")

    return RewriteResult(f"{last_user} {question}", "rule", "指代型追问，已拼接上一轮查询")
