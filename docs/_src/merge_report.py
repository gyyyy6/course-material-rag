#!/usr/bin/env python
"""把各章 Markdown 合成完整报告（docs/课程项目报告.md）。

为什么要这个脚本：合稿步骤此前一直是临时贴 python 片段跑的，没落到文件里。
结果是「只改章节源文件、忘了合稿」不会报错，但 `docs/课程项目报告.md` 与 PDF
原地不动——交付物与源文件悄悄分叉。PR #20 就这么丢过一次改动。

用法：
    python docs/_src/merge_report.py          # 只合稿
    python docs/_src/render_report.py         # 再渲染 PDF（A4，Edge headless）

依赖：只用标准库。
"""

from __future__ import annotations

import pathlib
import re
import sys

# 章序：摘要 → 第 1~7 章 → 附录。改章节文件名时同步改这里。
CHAPTERS: list[tuple[str, str]] = [
    ("摘要", "docs/13-报告-摘要.md"),
    ("第 1 章", "docs/09-报告-第1章-需求与范围.md"),
    ("第 2 章", "docs/10-报告-第2章-系统设计.md"),
    ("第 3 章", "docs/11-报告-第3章-AI辅助开发过程.md"),
    ("第 4 章", "docs/07-报告-第4章-检索实现.md"),
    ("第 5 章", "docs/08-报告-第5章-测试与评测.md"),
    ("第 6-7 章 + 附录", "docs/12-报告-第6-7章与附录.md"),
]

OUTPUT = "docs/课程项目报告.md"
SEP = "\n\n---\n\n"


def main() -> int:
    root = pathlib.Path(__file__).resolve().parents[2]
    missing = [p for _, p in CHAPTERS if not (root / p).is_file()]
    if missing:
        print("缺章节源文件：\n  " + "\n  ".join(missing), file=sys.stderr)
        return 1

    parts: list[str] = []
    for name, rel in CHAPTERS:
        text = (root / rel).read_text(encoding="utf-8").strip()
        if not text:
            print(f"章节为空：{name}（{rel}）", file=sys.stderr)
            return 1
        parts.append(text)

    out = SEP.join(parts) + "\n"
    (root / OUTPUT).write_text(out, encoding="utf-8")

    cjk = len(re.findall(r"[\u4e00-\u9fff]", out))
    h1 = out.count("\n# ") + out.startswith("# ")
    print(f"合稿完成：{OUTPUT}")
    print(f"  章节 {len(parts)} 个，一级标题 {h1} 个，汉字 {cjk}，行数 {out.count(chr(10))}")
    print("  下一步：python docs/_src/render_report.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
