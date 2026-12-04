# 跨页切片的相邻块被当成重复丢掉，每页第一块永久检索不到

- 日期：2026-12-04
- 记录人：曾理（复核 PR #11 时补记；缺陷由王文挺在 Issue #9 提出并修复）
- 模块：M1 切片 / M2 检索去重（跨模块边界）

## 提示词或上下文

（缺陷源头是骨架期由 AI 生成的去重逻辑，原文如下，未做删改）

```python
def _dedupe(items: list[Retrieved]) -> list[Retrieved]:
    """同一文档相邻切片内容高度重叠，只保留得分更高的那块。"""
    kept: list[Retrieved] = []
    for item in items:
        if any(k.doc_id == item.doc_id and abs(k.seq - item.seq) <= 1 for k in kept):
            continue
        kept.append(item)
    return kept
```

## AI 给的

上面这段逻辑。注释写的是「相邻切片**内容高度重叠**」，判据却只有 `abs(seq 差) <= 1`——
把「相邻」直接等同于「重叠」，没有任何文本比对。

## 实际跑出来的

PR #8 把 `seq` 改成按文档全局重编号之后，页 1 末块与页 2 首块的 seq 恰好只差 1，
于是页 2 首块被判定为「与页 1 末块重复」而丢弃。在合并后的 `main` 上复现：

```
$ python -m pytest tests/test_tmp_crosspage_check.py -q
[main] 召回的页码 = [2]
AssertionError: main 上跨页块被丢掉，只回 [2]
```

查询「提交 评分标准」，两份语料明明是同一份两页 PDF，结果只回第 2 页——
第 1 页「第一次作业：提交需求文档与用例图」整块消失。

## 人怎么判断它错了

三条依据，缺一条都不足以定性：

1. **PRD AC-5** 要求「回答带引用，引用含标题与片段」。整页内容检索不到，等于该页对用户不存在。
2. **`indexer` 是逐页调用 `chunk_text` 的**（读代码可确认），页与页之间根本没有重叠窗口，
   所以「跨页相邻」在语义上不可能重叠——判据的前提就不成立。
3. **实测**：同一份 PDF、同一句查询，第 1 页的内容一条都不出现，但直接搜「第一次作业」
   又能命中，说明数据在库里、是排序阶段被丢掉的。

## 怎么改的

PR #11 把「相邻」改成「同页 + seq 相邻 + 文本确有重叠」三个条件同时成立：

```python
dup = any(
    k.doc_id == item.doc_id
    and k.page == item.page
    and abs(k.seq - item.seq) <= 1
    and _shared_tail_head(k.text, item.text) >= DEDUPE_OVERLAP   # 20 字
    for k in kept
)
```

顺带修了同一 PR 里的两个连带问题：`_hard_split` 按固定步进会多切一个被前块完全包含的尾块；
`flush()` 重置 `buf` 之后丢掉了重叠尾巴，导致「上一块」与「第一个硬切块」之间断了重叠。

**为什么不用「只删 page 字段判断」这种更省事的改法**：只加 `page` 相等在单页文档上会失效
（单页里相邻块确实重叠，需要去重），所以必须保留文本重叠这层判断。

## 复测

```
$ python -m pytest
41 passed

$ python scripts/run_eval.py --rebuild
检索题 20   Hit@1 85%   Hit@3 95%
拒答题 5   拒答正确 5/5
相关问题误拒 1/20    引用可点开率 25/25
```

跨页用例 `test_search_keeps_cross_page_chunks` 已进回归集，页码断言为 `[1, 2]`。

## 这条记录本身的问题（如实写下）

- 缺陷在 PR #8 合入后由**复核**发现，不是在评审时发现——说明当时的 review 只看懂了
  「seq 撞主键」，没有顺着「seq 变了，还有谁在依赖 seq」往下想。
- 修复作者（M2）本人没有为这个缺陷写过程证据，是我在终审补记。按团队规范，
  失败记录应由发现者/修复者当场写；这条属于规范执行不到位。
