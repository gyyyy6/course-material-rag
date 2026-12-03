# 贡献指南

## 一次改动的完整流程

```bash
git checkout main && git pull
git checkout -b feat/m2-hybrid-score
# 改代码 + 写测试
python -m pytest && ruff check .
git add -A && git commit -m "feat(m2): 检索打分加未登录词权重"
git push -u origin feat/m2-hybrid-score
# 开 PR，填模板，找人 Review
```

## 分支命名

| 前缀 | 用途 | 例 |
| --- | --- | --- |
| `feat/` | 新功能 | `feat/m3-llm-rewrite` |
| `fix/` | 修缺陷 | `fix/m1-pdf-page-offset` |
| `test/` | 只加测试 | `test/m2-eval-cases` |
| `docs/` | 只改文档 | `docs/report-ch3` |
| `chore/` | 杂活 | `chore/bump-deps` |

格式：`<前缀>/<模块号>-<三到五个字>`。模块号用 M1~M4，一眼看出谁该 Review。

## 提交信息

```
<type>(<scope>): <做了什么>

<可选：为什么这么做>
```

type：feat / fix / test / docs / chore / refactor
scope：m1 / m2 / m3 / m4 / db / web / ci / docs

一个提交做一件事。**不要把格式化改动和逻辑改动混在一个提交里**，Review 时没法看。

## Review 规则

1. 每个 PR 至少 1 人 Review，作者不能自己合。
2. Review 只看四件事：边界条件、错误处理、无用抽象、与现有约定冲突。
3. 提意见时说位置 + 原因，不说「这里不太好」。
4. 作者可以反驳，但要在 PR 里写清理由——这些理由就是报告里「被拒绝的 AI 建议」的素材。

## 测试要求

- 新增对外行为必须有测试，并且**先在旧代码上跑红**（否则不知道测试是不是真在测东西）
- 修 bug 必须先补复现用例
- 涉及检索打分的改动，跑 `python scripts/run_eval.py` 并贴出前后 Hit@ 对比

## 不要做的事

- 不要提交 `data/`、`.env`、`__pycache__`（`.gitignore` 已挡，但别用 `git add -f` 绕过）
- 不要为了「看起来完整」写空函数或 TODO 占位混过 Review
- 不要在 main 上直接提交（保护分支会拒，别试）
