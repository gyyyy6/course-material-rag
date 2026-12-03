# 无标点长段落切不碎：3600 字塞进一个 chunk

- 日期：2026-12-03 / 记录人：曾理 / 模块：M1 资料解析与索引
- 提示词或上下文：核查 `Issue #2` 里「超长单段落切片」这一条是否真的做了

## AI 给的

AI 给出的判断是「chunker 已按句子切分，超长段落会被拆开」，依据是 `chunker.py` 的注释：

> 按段落聚合到目标长度，超长段落再按句子切

以及 `SENTENCE_END` 正则确实按 `。！？!?；;` 切句。

## 实际跑出来的

直接调用切片函数，输入一段 3600 字、中间没有任何标点的文本（`"课程资料" * 900`），`size=600`：

```
chunk 数：1
  seq=0 长度=3600
期望：每块 ≤ 约 600-700 字；实际最长 = 3600
```

`size` 参数完全失效。

## 人怎么判断它错了

读代码发现真正的切分条件是：

```python
if buf_len + len(sentence) > size and buf_len > overlap:
    flush()
```

`_split_sentences` 只能按标点切句。如果整段没有标点，它返回的就是**一句话**；此时 `buf_len` 还是 0，第二个条件 `0 > overlap` 为假，于是这句话被原样塞进 `buf`，一块都不切。

注释写的是「超长段落再按句子切」，代码实现的是「超长段落按句子切，但句子本身超长就没办法」。注释给了错误的安全感——这比没有注释更危险。

现实场景不罕见：表格转文本、代码块、从公众号或 PDF 复制出来的整段、以及某些 OCR 输出，都可能长距离没有句号。

## 怎么改的

增加无标点兜底 `_hard_split`：单句长度超过 `size` 时，按 `size - overlap` 为步长做滑动窗口硬切，保证每块 ≤ `size` 且相邻块之间保留 `overlap` 字的重叠（避免答案正好落在切缝上被切断）。

```python
def _hard_split(sentence: str, size: int, overlap: int) -> list[str]:
    step = max(1, size - overlap)
    return [sentence[i : i + size] for i in range(0, len(sentence), step)]
```

在主循环里，命中超长句时先把已有 buffer 落盘（`flush()`），再逐块产出硬切结果，并把 `buf` 清空——因为硬切块本身已经带重叠，再保留尾部会造成重复。

没有选择「直接把 `size` 调大」或「限制上传长度」，因为那些做法是把问题挪走而不是修掉：检索质量取决于块大小稳定，不能依输入内容浮动。

## 复测

```
python -m pytest
29 passed
```

新增两个用例：

- `test_chunk_text_hard_splits_unpunctuated_paragraph`：2400 字无标点 → 至少 5 块，最长 ≤ 400，且相邻块有重叠
- `test_chunk_text_long_paragraph_keeps_following_sentence`：硬切之后紧跟的正常句子不能被吞掉或错位

原有用例 `test_chunk_text_keeps_heading_and_overlap` 仍通过，说明正常带标点的文本切片行为未受影响。
