# idf 只对「语料中出现过的词」求和，导致无关问题拿到满分

- 日期：2026-12-03 / 记录人：曾理 / 模块：M2 检索打分

## 提示词或上下文

给 AI 的任务是「实现检索打分：coverage = 命中词项 idf 之和 / 查询词项 idf 之和」，并附了
`chunk_terms` 表结构和评测集。**没有明确说「语料里不存在的查询词也要参与分母」**。

## AI 给的

```python
rows = conn.execute("SELECT term, COUNT(*) df FROM chunk_terms WHERE term IN (...) GROUP BY term")
weights = {r["term"]: math.log(1 + total / max(1, r["df"])) for r in rows}
return weights, sum(weights.values())
```

`weights` 的键只来自 SQL 结果，也就是**只包含在语料里出现过的词**。

## 实际跑出来的

```
$ python scripts/run_eval.py --rebuild
题数 15   Hit@1 67%   Hit@3 80%
失败用例：
  - 未拒答  量子计算机的退相干时间是多少  top=0.8125
```

「量子计算机的退相干时间是多少」被判为相关，得分 0.8125，远高于 0.32 的拒答阈值。

## 人怎么判断它错了

手工把查询切词：`量子/子计/计算/算机/机的/的退/退相/相干/干时/时间/...`。
语料中只有「计算」一词出现（AI 导论那份资料有「计算题」）。
如果分母只算「计算」这一个词的 idf，coverage 就是 1.0 —— 一个词命中就满分，显然不合理。
这直接违反 AC-6「与资料无关的问题必须拒答」，而且是**部分命中**这种更隐蔽的情况，
原有单元测试（零命中）盖不到。

## 怎么改的

给**每个查询词项**都算权重，未登录词按 df=0.5 处理（权重高于任何已登录词，
语义是「最该被匹配、却一个都没匹配上」）：

```python
df_map = {r["term"]: r["df"] for r in rows}
weights = {t: math.log(1 + total / max(0.5, float(df_map.get(t, 0)))) for t in terms}
```

选择改分母而不是「加一条 if 判断词项缺失就拒答」，因为后者会让「同义表达」问题全部误拒，
把问题从「该拒的没拒」升级成「该答的不答」。

## 复测

```
$ python scripts/run_eval.py --rebuild
检索题 12   Hit@1 92%   Hit@3 100%
拒答题 3   拒答正确 3/3
```

并补了回归用例 `test_partial_term_overlap_still_abstains`：先导入一段含「计算」的资料，
再问量子退相干，必须拒答。`26 passed`。
