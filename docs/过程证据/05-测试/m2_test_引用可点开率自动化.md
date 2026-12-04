# 「引用可点开率 100%」原来只靠人工抽查，现在改成自动审计

- 日期：2026-12-04 / 记录人：王文挺 / 模块：M2 检索与引用（来源引用）

## 起因

PRD §7 列了四条指标，其中「引用可点开率 100%」的测法写的是「引用校验 + 人工抽查」。
引用校验只管 LLM 生成时的编号范围，人工抽查不可复现——**这条指标实际上从来没有被真正测过**。
答辩若被追问「你怎么知道每条引用都点得开」，只能答「我点过几个」。

## 原来错在哪

先看 `_check_citations` 的原实现：

```python
marks = [int(m) for m in CITE_RE.findall(text)]
if not marks:
    return False, "回答未标注任何来源编号"
if max(marks) > n_hits:
    return False, f"出现越界来源编号 [{max(marks)}]，仅有 {n_hits} 条资料"
return True, ""
```

只判上界。`[0]` 的 `max` 是 0，永远不大于 `n_hits`，于是**「引用第 0 条资料」这种不存在的编号能一路通过校验**。
实测：

```
>>> _check_citations("[0] 结论", 3)
(True, '')
```

## 怎么改的

1. `_check_citations` 补下界：`min(marks) < 1` 直接判非法（这是 M3 的文件，已在 PR 里 @lirenlusi 复核）。
2. 新增 `app/rag/citation_audit.py`，把「可点开」拆成四条可机器判定的判据：
   - 正文每个 `[n]` 落在 `1..引用条数`
   - `chunk_id` 能在 `chunks` 查到
   - `doc_id` / `title` / `page` / `heading` 与库一致（否则点开的是另一份资料）
   - 去省略号后的片段必须是该切片原文的子串（否则点开看到的不是资料里的话）
3. `run_eval.py` 对 25 条评测题逐条调用审计，输出「引用可点开率」，不达标直接判 CI 红。
4. `tests/test_citations.py` 加 8 条用例：1 条正例 + 5 条各打一个洞的反例 + 拒答空引用 + `[0]` 回归。

## 写的时候踩到的坑

审计函数第一版用了 `with connect(db_path) as conn:`。`sqlite3.Connection` 的 `with` 只管事务不管关闭，
连接泄漏后**下一个测试删临时库直接 `PermissionError`**——和 `docs/过程证据/04-失败与纠偏/m1_fail_sqlite连接未关闭.md`
是一模一样的问题，只不过这次是我自己写的。改成 `db.session()` 后消失。

## 复测

```
$ python -m pytest -q
37 passed

$ python scripts/run_eval.py --rebuild
检索题 20   Hit@1 85%   Hit@3 95%
拒答题 5   拒答正确 5/5
相关问题误拒 1/20（PRD 要求 ≤10%）
引用可点开率 25/25（PRD 要求 100%）
通过
```

## 这条证据能说明什么

同样是「100%」，区别在于：**人工抽查的 100% 是「我没发现问题」，自动审计的 100% 是「25 条题、每条引用的四个字段都逐项对过库」**。
报告第 5 章讲「测试与验证」时，这一条比任何截图都有说服力。
