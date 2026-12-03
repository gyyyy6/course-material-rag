# 多页 PDF 上传直接 500：跨页 chunk_id 撞主键

- 日期：2026-12-03 / 记录人：曾理 / 模块：M1 资料解析与索引
- 提示词或上下文：为 `Issue #2` 补「PDF 页码定位」的端到端测试时，需要一份真实的多页 PDF 作为测试夹具

## AI 给的

AI 先按组件逐段核对，结论是「PDF 页码链路是通的」：

- `loader._pdf_pages` 正确产出 `Page(page=1, ...)`、`Page(page=2, ...)`
- `chunks` 表有 `page` 列
- `indexer` 的 INSERT 语句里带 `chunk.page`
- `answer.py` 的出处串会拼「第 N 页」

并据此判断「功能没问题，只是缺测试」。

## 实际跑出来的

用 pymupdf 生成一份两页 PDF 存成 `tests/fixtures/two_pages.pdf`，通过 API 上传：

```
sqlite3.IntegrityError: UNIQUE constraint failed: chunks.id
app\ingest\indexer.py:71
```

上传接口直接 500，文件进不了库。

## 人怎么判断它错了

组件级核对没有覆盖**跨页组合**这一层：`chunk_text()` 每调用一次都从 `seq=0` 开始编号，而 `indexer` 用 `f"{doc_id}:{chunk.seq}"` 当主键。于是第 1 页产出 `doc:0..doc:9`，第 2 页又产出 `doc:0..doc:9`，第二页第一个 chunk 就撞主键。

之前 26 个用例里没有一个 PDF 用例，`test_ingest.py` 全是 md 文本（单页），所以这条路径从未被执行过。这也说明「人工顺着代码看一遍」不能替代一次真实调用。

## 怎么改的

没有改主键格式（那会让历史数据的 id 全变），而是在 `indexer` 收集阶段按文档全局重编号，保持「一个文档内 seq 连续」这个语义：

```python
for page in pages:
    for chunk in chunk_text(page.text, ..., page.page):
        # 按页切片时每页都从 seq=0 开始，跨页会撞 chunk_id（doc:0 重复）
        # 这里按文档全局重编号，保证 chunk_id 唯一
        chunk.seq = len(chunks)
        chunks.append(chunk)
```

顺带修了一处不一致：`Retrieved.label` 原本输出 `p.2`，而 Prompt 里的出处写「第2页」，同一份回答出现两套写法。统一为「第N页」（`app/rag/retriever.py`）。

## 复测

```
python -m pytest
29 passed
```

新增 `test_pdf_page_number_reaches_citation`：上传两页 PDF → 提问 → 断言 `citations[0].page == 2` 且回答出处串里有「第2页」。用例数从 26 增至 29，ruff 零告警，检索评测仍为 Hit@1 92% / Hit@3 100% / 拒答 3/3。
