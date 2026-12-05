"""把 docs/课程项目报告.md 渲染成 A4 PDF（Edge headless）。

用法：python docs/_src/render_report.py
产出：docs/_src/课程项目报告.html 与 docs/课程项目报告.pdf
"""

from __future__ import annotations

import pathlib
import subprocess
import sys

import markdown

ROOT = pathlib.Path(__file__).resolve().parents[2]
SRC = ROOT / "docs" / "课程项目报告.md"
OUT_DIR = ROOT / "docs" / "_src"
HTML = OUT_DIR / "课程项目报告.html"
PDF = ROOT / "docs" / "课程项目报告.pdf"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

CSS = """
@page { size: A4; margin: 12mm 11mm 12mm 11mm; }
* { box-sizing: border-box; }
body {
  font-family: "Microsoft YaHei", "PingFang SC", "Source Han Sans SC", sans-serif;
  font-size: 9.4pt; line-height: 1.47; color: #1a1a1a; margin: 0;
  text-align: justify; word-break: break-word;
}
h1 {
  font-size: 14.5pt; margin: 18pt 0 8pt; padding: 8pt 0 4pt;
  border-top: 1pt solid #ddd; border-bottom: 1.5pt solid #1a1a1a;
  break-after: avoid; break-inside: avoid;
}
h1:first-of-type {
  margin-top: 0; padding-top: 0; border-top: none;
  border-bottom: 2.5pt solid #1a1a1a; font-size: 18pt;
}
h2 { font-size: 11.4pt; margin: 9pt 0 4pt; break-after: avoid; }
h3 { font-size: 10.4pt; margin: 8pt 0 4pt; break-after: avoid; color: #222; }
h4 { font-size: 10.5pt; margin: 10pt 0 5pt; break-after: avoid; }
p { margin: 0 0 5pt; }
ul, ol { margin: 0 0 6pt; padding-left: 16pt; }
li { margin-bottom: 1.5pt; }
strong { font-weight: 600; }
code {
  font-family: Consolas, "Cascadia Mono", "Microsoft YaHei", monospace;
  font-size: 8.8pt; background: #f4f4f4; padding: 1px 3px; border-radius: 2px;
}
pre {
  background: #f7f7f7; border: 0.5pt solid #ddd; border-left: 2.5pt solid #666;
  padding: 7pt 9pt; margin: 0 0 9pt; overflow-x: auto;
  break-inside: avoid; font-size: 7.9pt; line-height: 1.42;
}
pre code { background: none; padding: 0; font-size: 7.9pt; }
table {
  border-collapse: collapse; width: 100%; margin: 0 0 8pt;
  font-size: 8.4pt; line-height: 1.42;
}
th, td { border: 0.5pt solid #bbb; padding: 2.6pt 4pt; vertical-align: top; text-align: left; }
th { background: #eee; font-weight: 600; white-space: nowrap; }
td:first-child code { white-space: nowrap; }
td:first-child { min-width: 3.6em; }
tr { break-inside: avoid; }
thead { display: table-header-group; }
blockquote {
  margin: 0 0 7pt; padding: 4pt 9pt; background: #fafafa;
  border-left: 2.5pt solid #999; color: #333; font-size: 9pt;
}
blockquote p:last-child { margin-bottom: 0; }
hr { border: none; border-top: 0.5pt solid #ccc; margin: 8pt 0; }
a { color: #1a4d8f; text-decoration: none; }
"""


def main() -> int:
    if not SRC.exists():
        print(f"找不到 {SRC}", file=sys.stderr)
        return 1

    text = SRC.read_text(encoding="utf-8")
    body = markdown.markdown(
        text,
        extensions=["tables", "fenced_code", "attr_list", "sane_lists", "toc"],
    )
    html = (
        "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
        "<title>课程资料检索助手 期末项目报告</title>"
        f"<style>{CSS}</style></head><body>{body}</body></html>"
    )
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    HTML.write_text(html, encoding="utf-8")
    print(f"HTML: {HTML}")

    if not pathlib.Path(EDGE).exists():
        print("未找到 Edge，跳过 PDF", file=sys.stderr)
        return 1

    cmd = [
        EDGE,
        "--headless",
        "--disable-gpu",
        "--no-pdf-header-footer",
        f"--print-to-pdf={PDF}",
        HTML.as_uri(),
    ]
    subprocess.run(cmd, check=True, timeout=180)
    size = PDF.stat().st_size / 1024 if PDF.exists() else 0
    print(f"PDF: {PDF} ({size:.0f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
