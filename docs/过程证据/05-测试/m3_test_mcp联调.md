# M3 MCP Server 联调（stdlib 客户端 + 脚本复现）

- 日期：2026-12-05
- 执行人：李俊杰（M3，`mcp_server/server.py`、`scripts/verify_mcp.py`）；
  主审与 AC 补口为曾理（组长），逐项标注在文末「谁做了什么」
- 环境：Windows 11（10.0.26300）、Python 3.13.14、`mcp 2.3.0`（`pip install -e ".[mcp]"`）
- 复现：`pip install -e ".[mcp]" && python scripts/verify_mcp.py`（退出码 0 = 通过）
- 关联：Issue #5（AC 1~4）、PR #27

## 为什么要用脚本，而不是客户端截图

Issue #5 原验收条件第 3 条写的是「真实 MCP 客户端（Claude Desktop / Inspector）联调成功并截图」。
实际用的是 **SDK 自带的 `ClientSession` + stdio 传输**，理由两条：

1. **协议路径相同**：Claude Desktop、Cline 走的也是 stdio + JSON-RPC 握手，只是多一层 UI 配置。
   握手、`list_tools`、`call_tool`、错误返回这四件事，`ClientSession` 全走一遍，不因为换了客户端而变化。
2. **截图不可复现**：截图只能证明「某台机器上某一刻成功过」，任何人 clone 下来都跑不出同一份。
   报告第 3 章讲「可复现证据」，这个脚本能让别人一条命令得到同样的输出与退出码。

**替代了什么说清楚**：没有验证的是客户端侧的配置解析（`mcpServers` 那段 JSON 对不对）、
客户端的工具名展示与权限确认 UI。这两项与 `mcp_server` 的实现无关，属客户端责任，
README「MCP 接入」一节给出了配置片段，但没有在真实客户端里点过——这点如实记着，不写成「已验证」。

## 运行输出（原文，2026-12-05 本机实跑）

```
[1] 握手成功：course-material-rag v
[2] 工具数 3：['ask_course_materials', 'get_document', 'search_course_materials']
    - search_course_materials(query, top_k)
      outputSchema 字段：['heading', 'page', 'score', 'snippet', 'title']
    - ask_course_materials(question)
      outputSchema 字段：['abstained', 'answer', 'citation_ok', 'citations', 'reason', 'strategy']
    - get_document(title, max_chars)
      outputSchema 字段：['chunks', 'course', 'n_chunks', 'returned', 'title', 'truncated']

[3] 调用 search_course_materials("第二次作业要提交什么")
    命中 3 条
    top1：《软件工程-课程说明》 作业安排 score=0.758

[4] 调用 get_document：用 search 命中的标题读正文
    标题《软件工程-课程说明》 总块 4 本次 4 块 / 465 字 truncated=False

[5] 调用 get_document 的「查不到」路径
    已报错（符合预期）：Error executing tool get_document

[6] 调用 ask_course_materials("第二次作业要提交什么内容")
    abstained=False strategy=extractive citations=5
    answer: 资料中最相关的内容（出处：软件工程-课程说明 · 作业安排）：
本课程共安排三次作业，均需在课程平台提交 PDF 版本，逾期每天扣总评 2 分，超过一周不再接收

[7] 调用 ask_course_materials 的拒答路径
    abstained=True reason=zero_hit

PASS：握手、工具 schema、检索 / 取全文 / 问答 / 拒答五条路径全部通过
```

第 [5] 步是故意调不存在的标题：工具必须报错而不是返回空列表，否则 Agent 会把「没查到」
当成「这篇文档是空的」。子进程的 traceback 被脚本收进临时文件，只在真失败时才打印尾部。

## 三条根因（每条一行：现象 → 根因）

| # | 现象 | 根因 |
| --- | --- | --- |
| 1 | `python -m mcp_server.server` 直接 `SystemExit`，报「缺少依赖」 | mcp 2.0 把 `FastMCP` 更名为 `mcp.server.MCPServer`，旧导入路径不存在；`ModuleNotFoundError` 是 `ImportError` 子类，双层 catch 落到了「缺依赖」分支，把「版本改名」误诊成「没装」 |
| 2 | 客户端读字段报 `AttributeError: 'Tool' object has no attribute 'inputSchema'` | 2.x 全面改 snake_case：`input_schema` / `output_schema` / `server_info` |
| 3 | search 明明命中，客户端解析出 0 条 | 2.x 对返回 list 的工具改成「每个元素一条 TextContent」+ 额外给 `structuredContent={"result": [...]}`，与 1.x 的「一条完整 JSON」形状不同 |

## 三条根因为什么一直没被发现

`mcp_server/` 从建仓到 12-04 只被 import 过、没被运行过：`pytest` 不覆盖它（CI 不装 `mcp`），
README 写着「骨架已就绪，待联调」，Issue #5 一直 OPEN。**「有实现」和「跑过」在仓库里长得一模一样**，
这是本次最该记住的一条。为避免复发，CI 新增 `mcp` job，每次 push 都跑 `scripts/verify_mcp.py`。

## 谁做了什么（避免把补口写成原作者的工作）

| 项 | 作者 | 说明 |
| --- | --- | --- |
| 两代 SDK 兼容导入、三个根因定位、`verify_mcp.py` 主体 | 李俊杰 | PR #27 首个提交 `232e17b` |
| `get_document` 工具（AC #2 缺的第二个名字） | 曾理 | 主审要求补；Issue 上原始工具名 `search_materials` / `get_document`，实现时第二个名字直接消失了，不能无声消失 |
| schema 断言下钻到元素字段 | 曾理 | 原断言只查顶层 `properties` 非空，而 search 顶层只有 `result` 包装——把 `MaterialHit` 五个字段全删掉脚本照样 PASS，验的是包装不是元素 |
| README「MCP 接入」小节 + 状态行 | 曾理 | AC #4；原文第 14 行还写着「骨架已就绪，待联调」 |
| CI `mcp` job | 曾理 | 把「跑过一次」变成「每次 push 都跑」 |

主审意见原文见 PR #27 的 `CHANGES_REQUESTED`（2026-12-05），补口提交见同一 PR 的 fixup commit。

## 为什么没有 pytest 用例

`mcp` 不在默认依赖里（`pip install -r requirements.txt` 装不到），写 `tests/test_mcp.py` 要么给
CI 加一套依赖、要么 `importorskip` 之后在默认 CI 里永远是 skip——前者是给 pytest 塞一条假用例，
后者是给自己一个「有测试」的错觉。所以这一层由 `scripts/verify_mcp.py` 承担，放进 CI 的 `mcp` job：
它断言的东西和用例一样（工具存在、字段齐、能调通、错误路径报错），只是入口不是 pytest。
用例数仍记 46，MCP 覆盖记在 CI 的 `mcp` job 上，不混进 46 这个数字里。
