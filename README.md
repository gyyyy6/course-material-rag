# 课程资料检索助手（Course Material RAG）

《AI 辅助软件开发》期末综合项目 · 4 人组

把散落在课件、作业说明、课程通知里的资料导入本地库，用自然语言提问，得到**带来源引用**的回答；资料里没有的内容明确拒答，不编造。

## 当前状态

| 项 | 状态 |
| --- | --- |
| 核心流程（导入 → 检索 → 引用） | 已跑通，`55 passed`；评测 Hit@3 100%（23 题）、拒答 5/5、引用可点开 28/28 |
| 扩展功能（多轮追问 + 证据不足拒答） | 已跑通（默认规则改写；LLM 改写已做 A/B，指标与规则打平，未接默认路径，见 Issue #4） |
| 可观测性（每请求一条 trace） | 已跑通，前端可查看 |
| MCP 工具封装 | 已跑通，3 个工具（`search` / `get_document` / `ask`）；`python scripts/verify_mcp.py` 一键复现，CI 每次 push 都跑 |
| 前端界面 | 可用，待视觉打磨 |

## 仓库与协作

远程仓库：<https://github.com/gyyyy6/course-material-rag>（Public）

```bash
git clone https://github.com/gyyyy6/course-material-rag.git
```

- 任务看板：<https://github.com/gyyyy6/course-material-rag/issues>（7 个 Issue 按 M1~M4 打标签，可直接认领）
- 协作者（Write 权限）：[@yesboy233](https://github.com/yesboy233)、[@lirenlusi](https://github.com/lirenlusi)、[@wwt1733](https://github.com/wwt1733)
- CI：每次 push / PR 自动跑 `ruff` + `pytest` + 检索评测，失败不许合并
- 协作规则见 [`CONTRIBUTING.md`](CONTRIBUTING.md)；分支命名 `feat/<模块>-<简述>`
- `main` 已开启分支保护：**必须 1 人 Review + CI 通过**才能合并，组员直接 push 被拒绝；`CODEOWNERS` 自动指派模块负责人（组长账号保留应急绕过权）

## 快速开始

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python -m uvicorn app.main:app --reload --port 8000
```

打开 <http://127.0.0.1:8000> ，导入文件后即可提问。跑测试：

```bash
python -m pytest
```

**离线可用**：不配置 LLM 时系统走抽取式回答（直接引用原文片段），任何机器上都能复现演示。
配置方式见 `.env.example`，密钥只放本机环境变量，**禁止提交到仓库**。

**从旧版本升级**：2026-12-05 起倒排会登记文档标题与章节名。旧库不跑脚本就仍是旧行为（按课程名提问会召回不到），升级后执行一次：

```bash
python scripts/reindex.py      # 只重算倒排，不动切片，不必重新上传资料
```

## 功能

- **资料导入**：txt / md / pdf / docx，按内容哈希去重，PDF 保留页码
- **检索**：中文二元切分自建倒排索引 + IDF 加权覆盖率打分，返回片段与出处
- **来源引用**：每条回答标注 `[n]`，可定位到《文件名》+ 页码 + 章节标题
- **多轮追问**（扩展）：指代型问题自动补全上一轮主题后再检索
- **证据不足拒答**（扩展）：零命中或相关度低于阈值时明确说「资料里没有」
- **可观测**：每次请求记录 rewrite / retrieve / answer 各步耗时与关键中间量
- **MCP 工具**（可选）：把检索能力暴露成 MCP Server，供任意 Agent 调用（三个工具，见下节）

## MCP 接入（可选）

把检索能力挂给任意支持 MCP 的客户端（Cline、Claude Desktop、自研 Agent）。服务端走 stdio 传输，不需要起 HTTP 端口。

```bash
pip install -e ".[mcp]"
python scripts/verify_mcp.py     # 起服务 → 握手 → 列工具 → 调工具 → 验拒答，退出码 0 即通过
```

客户端配置（Claude Desktop 的 `claude_desktop_config.json`，Cline 同理填在同一段）：

```json
{
  "mcpServers": {
    "course-material-rag": {
      "command": "/绝对路径/.venv/bin/python",
      "args": ["-m", "mcp_server.server"],
      "cwd": "/绝对路径/course-material-rag",
      "env": { "CMR_DB_PATH": "/绝对路径/course-material-rag/data/cmr.sqlite3" }
    }
  }
}
```

两处容易踩：`command` 要填虚拟环境里的 python（否则客户端用到没装 `mcp` 的系统解释器）；
`cwd` 必须是仓库根（`mcp_server` 不是安装包，靠当前目录才能 import `app`）。

| 工具 | 入参 | 返回 | 什么时候用 |
| --- | --- | --- | --- |
| `search_course_materials` | `query`、`top_k=5` | `list[MaterialHit]`：title / page / heading / snippet / score | 先定位到片段 |
| `get_document` | `title`、`max_chars=6000` | `DocumentOut`：title / course / n_chunks / returned / truncated / chunks[] | 片段不够，要读上下文 |
| `ask_course_materials` | `question` | `AnswerOut`：answer / abstained / reason / strategy / citation_ok / citations[] | 直接要带出处的回答 |

三个工具是「先搜、再看、再问」的关系：search 只给 120 字片段；要通读或核对整段原文用
`get_document`（`title` 用 search 返回的准确标题，只传一部分时唯一匹配会自动补全，多篇匹配会报错并列出候选，
避免读错文档）；`ask` 会走拒答逻辑，资料里没有就说没有，不编造。

依赖上 1.x 与 2.x 都支持：优先 `mcp.server.MCPServer`（2.x 的改名），回退 `mcp.server.fastmcp.FastMCP`（1.x）；
两个版本的工具 schema 字段命名不同（`input_schema` vs `inputSchema`），`verify_mcp.py` 两套都认。

## 目录结构

```
app/
  config.py            配置（全部来自环境变量）
  db.py                SQLite schema 与事务
  ingest/
    loader.py          解析 txt/md/pdf/docx，保留页码
    chunker.py         按段落切片 + 重叠窗口
    indexer.py         建索引、去重、删除、统计
  rag/
    terms.py           中英词项切分、追问判定
    retriever.py       倒排召回 + 加权打分 + 片段窗口
    query_rewrite.py   追问改写（规则 / LLM 两级降级）
    answer.py          抽取式回答、引用校验、拒答
    llm.py             OpenAI 兼容客户端（标准库实现）
  obs/trace.py         请求级 trace 记录
  main.py              FastAPI 路由
web/                   原生 HTML/CSS/JS 前端（无构建链）
tests/                 pytest，51 个用例
eval/                  检索评测题集
mcp_server/            MCP Server 封装
docs/                  需求、设计、分工、规范、报告大纲
```

## 团队分工

| 成员 | 模块 | 报告章节主笔 |
| --- | --- | --- |
| 曾理（组长） | 资料解析与索引管线、系统集成 | 1 需求与范围、2 系统设计 |
| 王文挺 | 检索打分与来源引用、评测集 | 4 实现（检索部分）、5 测试（评测部分） |
| 李俊杰 | 多轮改写与拒答、LLM 接入、MCP | 3 AI 辅助开发过程 |
| 胡亿臣 | 前端、可观测面板、测试与安全、CI | 5 测试与安全、4 实现（前端） |

完整 WBS、四周排期、协作规则见 [`docs/03-分工与排期.md`](docs/03-分工与排期.md)；成员与账号对照见 [`docs/团队成员.md`](docs/团队成员.md)。

## 已知限制

1. 规则改写只能拼接字面词，无法把「占多少分」扩展成「评分标准」。Issue #4 的 A/B 显示 LLM 改写在这 5 条上也没赢（Hit@1 打平），真正的瓶颈在追问判定漏判，见 7.5.3。
2. 纯关键词检索对同义表达不敏感，向量召回是下一轮迭代项，当前先保证可复现与可解释。
3. 扫描版 PDF 无文字层，导入会失败并给出提示（未接 OCR）。

## 文档索引

- [团队成员与账号对照](docs/团队成员.md)
- [起步指南（含远程仓库创建）](docs/00-起步指南.md)
- [需求与范围 PRD](docs/01-需求与范围.md)
- [系统设计](docs/02-系统设计.md)
- [分工与排期](docs/03-分工与排期.md)
- [AI 辅助开发规范](docs/04-AI辅助开发规范.md)
- [测试与安全计划](docs/05-测试与安全计划.md)
- [报告大纲与素材映射](docs/06-报告大纲与素材映射.md)
- [过程证据规范](docs/过程证据/README.md)
