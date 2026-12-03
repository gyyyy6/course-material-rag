"""可观测性：一次请求一条 trace，逐步骤记录耗时与关键中间量。

不引入 OpenTelemetry（课程规模用不上，且会拖慢启动），但保留同一套语义：
trace_id -> step(name, ms, data)。前端可观测面板直接消费 /api/trace/{id}。
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any

from app.config import Settings
from app.db import session


def new_trace_id() -> str:
    return uuid.uuid4().hex[:16]


class Trace:
    def __init__(self, trace_id: str | None = None, session_id: str | None = None) -> None:
        self.id = trace_id or new_trace_id()
        self.session_id = session_id
        self.steps: list[dict[str, Any]] = []
        self._t0 = time.perf_counter()

    @contextmanager
    def step(self, name: str, **data: Any) -> Iterator[dict[str, Any]]:
        """with trace.step("retrieve", query=q) as st: st["hits"] = 5"""
        started = time.perf_counter()
        payload: dict[str, Any] = dict(data)
        try:
            yield payload
        finally:
            self.steps.append(
                {
                    "name": name,
                    "ms": round((time.perf_counter() - started) * 1000, 2),
                    "data": payload,
                }
            )

    def add(self, name: str, ms: float = 0.0, **data: Any) -> None:
        self.steps.append({"name": name, "ms": round(ms, 2), "data": data})

    def total_ms(self) -> float:
        return round((time.perf_counter() - self._t0) * 1000, 2)

    def as_dict(self) -> dict:
        return {
            "trace_id": self.id,
            "session_id": self.session_id,
            "total_ms": self.total_ms(),
            "steps": self.steps,
        }

    def save(self, settings: Settings) -> None:
        now = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")
        with session(settings.db_path) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO traces (id, session_id, created_at, steps) VALUES (?,?,?,?)",
                (self.id, self.session_id, now, json.dumps(self.steps, ensure_ascii=False)),
            )


def load_trace(trace_id: str, settings: Settings) -> dict | None:
    with session(settings.db_path) as conn:
        row = conn.execute("SELECT * FROM traces WHERE id = ?", (trace_id,)).fetchone()
    if not row:
        return None
    return {
        "trace_id": row["id"],
        "session_id": row["session_id"],
        "created_at": row["created_at"],
        "steps": json.loads(row["steps"]),
    }
