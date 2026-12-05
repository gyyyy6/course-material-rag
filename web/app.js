/* 前端逻辑：全部使用 textContent / createElement 渲染，禁止 innerHTML 拼接，
   避免资料内容里的 HTML 造成 XSS（见 docs/05-测试与安全计划.md）。 */

const state = { sessionId: null, files: [] };

const $ = (id) => document.getElementById(id);

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

async function api(path, options) {
  const res = await fetch(path, options);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail || body);
    throw new Error(detail || `请求失败 (${res.status})`);
  }
  return body;
}

function setHint(text, kind) {
  const hint = $("uploadHint");
  hint.textContent = text || "";
  hint.className = "hint" + (kind ? " " + kind : "");
}

/* ---------- 资料库 ---------- */

async function refresh() {
  const [stats, docs] = await Promise.all([api("/api/stats"), api("/api/documents")]);
  $("statsBar").textContent = `资料 ${stats.documents} 篇 · 切片 ${stats.chunks} 段 · 词项 ${stats.terms}`;
  const list = $("docList");
  list.replaceChildren();
  if (!docs.items.length) {
    list.append(el("li", "doc-sub", "还没有资料，先导入课件或作业说明。"));
    return;
  }
  for (const doc of docs.items) {
    const li = el("li");
    const box = el("div");
    box.append(el("div", "doc-title", doc.title));
    box.append(
      el("div", "doc-sub", `${doc.course || "未归类"} · ${doc.n_chunks} 段 · ${doc.ext.replace(".", "")}`)
    );
    const del = el("button", "doc-del", "删除");
    del.type = "button";
    del.addEventListener("click", async () => {
      if (!confirm(`确定删除《${doc.title}》？`)) return;
      await api(`/api/documents/${doc.id}`, { method: "DELETE" });
      await refresh();
    });
    li.append(box, del);
    list.append(li);
  }
}

function bindUpload() {
  const input = $("file");
  const drop = $("fileDrop");
  const label = $("fileLabel");

  const showFile = () => {
    const file = input.files && input.files[0];
    label.textContent = file ? `${file.name} · ${(file.size / 1024).toFixed(0)} KB` : "选择或拖入文件 · txt / md / pdf / docx";
  };

  input.addEventListener("change", showFile);
  drop.addEventListener("dragover", (e) => {
    e.preventDefault();
    drop.classList.add("over");
  });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", (e) => {
    e.preventDefault();
    drop.classList.remove("over");
    if (e.dataTransfer.files.length) {
      input.files = e.dataTransfer.files;
      showFile();
    }
  });

  $("uploadForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const file = input.files && input.files[0];
    if (!file) return setHint("先选一个文件", "err");
    const form = new FormData();
    form.append("file", file);
    form.append("course", $("course").value.trim());
    $("uploadBtn").disabled = true;
    setHint("正在解析并建索引…");
    try {
      const out = await api("/api/documents", { method: "POST", body: form });
      setHint(
        out.duplicate
          ? `《${out.title}》已在库中（内容哈希相同），跳过重复导入`
          : `已导入《${out.title}》：${out.n_chunks} 段 / ${out.n_chars} 字`,
        "ok"
      );
      input.value = "";
      label.textContent = "选择或拖入文件 · txt / md / pdf / docx";
      await refresh();
    } catch (err) {
      setHint(err.message, "err");
    } finally {
      $("uploadBtn").disabled = false;
    }
  });
}

/* ---------- 对话 ---------- */

function appendMessage(role, text, options = {}) {
  const wrap = el("div", "msg " + role);
  const bubble = el("div", "bubble", text);
  if (options.abstain) bubble.classList.add("abstain");
  if (options.citations && options.citations.length) {
    const list = el("div", "cite-list");
    for (const c of options.citations) {
      const item = el("div", "cite");
      const head = el("b", null, `[${c.index}] 《${c.title}》`);
      const where = el("span", null, c.page ? ` 第${c.page}页` : c.heading ? ` ${c.heading}` : "");
      const snip = el("span", "snippet", c.snippet);
      item.append(head, where, snip);
      list.append(item);
    }
    bubble.append(list);
  }
  wrap.append(bubble);
  $("messages").append(wrap);
  $("messages").scrollTop = $("messages").scrollHeight;
}

function renderTrace(traceId, payload) {
  const steps = $("traceSteps");
  steps.replaceChildren();
  $("traceSummary").textContent = `trace ${traceId} · 总耗时 ${payload.total_ms ?? "-"} ms`;
  $("traceNote").textContent = "";
  const list = payload.steps || [];
  if (!list.length) return;

  for (const step of list) {
    const li = el("li");
    const row = el("div", "row");
    row.append(el("span", null, step.name), el("span", null, `${step.ms} ms`));
    li.append(row);
    const data = step.data || {};
    const bits = [];
    if (data.query) bits.push(`query: ${data.query}`);
    if (data.strategy) bits.push(`strategy: ${data.strategy}`);
    if (data.hits !== undefined) bits.push(`hits: ${data.hits}`);
    if (data.top_score !== undefined) bits.push(`top: ${data.top_score}`);
    if (data.abstained !== undefined) bits.push(`abstained: ${data.abstained}`);
    if (data.citation_ok === false) bits.push("citation_ok: false");
    if (data.note) bits.push(data.note);
    if (bits.length) li.append(el("div", "why", bits.join(" · ")));
    steps.append(li);
  }
}

// totalMs / note 由调用方传入：/api/trace 只回 steps 与 created_at，
// 不带总耗时与改写策略，直接覆盖会把面板显示成「总耗时 - ms」。
async function loadTrace(traceId, totalMs, note) {
  try {
    const data = await api(`/api/trace/${traceId}`);
    renderTrace(traceId, { total_ms: totalMs ?? null, steps: data.steps });
    $("traceNote").textContent = note || `创建于 ${data.created_at}`;
  } catch (err) {
    $("traceNote").textContent = err.message;
  }
}

function bindAsk() {
  const box = $("question");

  box.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      $("askForm").requestSubmit();
    }
  });

  $("askForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const question = box.value.trim();
    if (!question) return;
    appendMessage("user", question);
    box.value = "";
    $("askBtn").disabled = true;
    try {
      const out = await api("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question, session_id: state.sessionId }),
      });
      state.sessionId = out.session_id;
      appendMessage("assistant", out.answer, { abstain: out.abstained, citations: out.citations });
      const notes = [];
      if (out.rewritten_query && out.rewritten_query !== question) {
        notes.push(`改写为「${out.rewritten_query}」（${out.rewrite_strategy}）`);
      }
      if (out.notes && out.notes.length) notes.push(...out.notes);
      const note = notes.join("；") || `策略：${out.strategy}`;
      renderTrace(out.trace_id, { total_ms: out.total_ms, steps: [] });
      await loadTrace(out.trace_id, out.total_ms, note);
    } catch (err) {
      appendMessage("assistant", "请求失败：" + err.message, { abstain: true });
    } finally {
      $("askBtn").disabled = false;
    }
  });

  $("searchOnlyBtn").addEventListener("click", async () => {
    const query = box.value.trim();
    if (!query) return;
    try {
      const out = await api("/api/search", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query, top_k: 5 }),
      });
      const lines = out.items.length
        ? out.items.map((it, i) => `${i + 1}. ${it.label}（${it.score}）\n${it.snippet}`).join("\n\n")
        : "没有命中任何片段。";
      appendMessage("assistant", `检索「${query}」：\n${lines}`);
      renderTrace(out.trace_id, { total_ms: out.total_ms, steps: [] });
      await loadTrace(out.trace_id, out.total_ms);
    } catch (err) {
      appendMessage("assistant", "检索失败：" + err.message, { abstain: true });
    }
  });

  $("resetBtn").addEventListener("click", () => {
    state.sessionId = null;
    $("messages").replaceChildren();
    $("traceSteps").replaceChildren();
    $("traceSummary").textContent = "已开始新会话";
    $("traceNote").textContent = "";
  });
}

/* ---------- LLM 状态 ---------- */

function bindLlmTag() {
  const tag = $("llmTag");
  const panel = $("llmPanel");
  tag.addEventListener("click", () => {
    const willOpen = panel.hidden;
    panel.hidden = !willOpen;
    tag.setAttribute("aria-expanded", String(willOpen));
  });
  document.addEventListener("click", (e) => {
    if (panel.hidden || tag.contains(e.target) || panel.contains(e.target)) return;
    panel.hidden = true;
    tag.setAttribute("aria-expanded", "false");
  });
}

function renderLlmState(health) {
  const tag = $("llmTag");
  const live = !!health.llm;
  tag.textContent = live ? "已接入 LLM ▾" : "离线抽取模式 ▾";
  tag.classList.toggle("live", live);
  $("llmTitle").textContent = live ? "已接入 LLM" : "当前为离线抽取模式";
  $("llmWhy").textContent = live
    ? `模型：${health.llm_model || "-"}`
    : health.llm_reason || "未接入 API Key";
  // 提示文案随状态切换：已接入时不能还写着「去设置 API Key」
  $("llmHintOff").hidden = live;
  $("llmHintOn").hidden = !live;
}

async function boot() {
  bindUpload();
  bindAsk();
  bindLlmTag();
  try {
    const health = await api("/api/health");
    renderLlmState(health);
    await refresh();
  } catch (err) {
    setHint("后端未就绪：" + err.message, "err");
  }
}

boot();
