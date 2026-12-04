# trace 面板总耗时永远是 `- ms`：后一次渲染把前一次的值覆盖了

- 日期：2026-12-04
- 记录人：胡亿臣（M4）
- 模块：可观测性（`web/app.js` + `app/obs/trace.py`）

## 提示词或上下文

> 让 trace 面板把每次请求的总耗时显示出来，并显示本次的改写策略。

## AI 给的

```js
async function loadTrace(traceId) {
  const data = await api(`/api/trace/${traceId}`);
  renderTrace(traceId, { total_ms: null, steps: data.steps });   // ← 这里
  $("traceNote").textContent = `创建于 ${data.created_at}`;        // ← 和这里
}
```

调用处先渲染了 `{ total_ms: out.total_ms }`，随后 `loadTrace` 用 `null` 又渲染了一次。

## 实际跑出来的

提问后右侧面板显示：

```
trace 3f2a91c0d4e7b1a9 · 总耗时 - ms
创建于 2026-12-04 17:02:11
```

追问时，本来该显示"改写为「…」（rule）"，也被"创建于 …"顶掉了。

## 人怎么判断它错了

`/api/trace/{id}` 只返回 `trace_id / session_id / created_at / steps`，**没有 `total_ms`**（`app/obs/trace.py:71`）。
所以 `null` 是必然结果，不是偶发。追问策略的提示同理——`renderTrace` 开头会把 `traceNote.textContent` 置空，
`loadTrace` 再写"创建于"，前一句直接被覆盖。

判断依据是接口返回字段，不是"看起来不对"：面板要显示的三个值里，有两个不在 `/api/trace` 的响应里。

## 怎么改的

不扩接口，改为由调用方把已知的值传进去（`out.total_ms` 来自 `/api/chat` 的响应）：

```js
async function loadTrace(traceId, totalMs, note) {
  renderTrace(traceId, { total_ms: totalMs ?? null, steps: data.steps });
  $("traceNote").textContent = note || `创建于 ${data.created_at}`;
}
```

没选"给 `/api/trace` 加 `total_ms` 字段"这个方案：那要改后端契约，牵动两个调用点和既有测试，
而前端本来就有这个值，属于舍近求远。

## 复测

- `tests/test_obs.py::test_trace_steps_carry_duration`：断言每步 `ms` 存在且非负（新增，回归用）
- 手动：提问 → 面板显示具体 ms；追问 → 底部显示"改写为「…」（rule）"
- PR #15，CI 3.10 / 3.12 双绿
