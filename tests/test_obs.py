"""M4 可观测性用例：trace 的每一步必须带耗时。

回归的是前端那个 bug：/api/trace 不返回 total_ms，面板被覆盖成「总耗时 - ms」。
接口侧保证 ms 一定存在且可累加，前端才有东西可显示。
"""

from __future__ import annotations


def test_trace_steps_carry_duration(client, se_doc):
    body = client.post("/api/chat", json={"question": "期末项目占总评多少分"}).json()
    assert body["total_ms"] >= 0

    trace = client.get(f"/api/trace/{body['trace_id']}").json()
    assert trace["steps"], "trace 至少要记录 rewrite/retrieve/answer"

    for step in trace["steps"]:
        assert isinstance(step["ms"], (int, float))
        assert step["ms"] >= 0
        assert step["name"]

    total = sum(step["ms"] for step in trace["steps"])
    assert total >= 0
