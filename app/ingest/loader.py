"""资料解析：把上传的文件解码为纯文本，并尽量保留页码。

支持 txt / md（内置），pdf / docx（可选依赖，缺失时给出明确提示而不是崩溃）。
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

SUPPORTED_EXT = {".txt", ".md", ".markdown", ".pdf", ".docx"}
MAX_NAME_LEN = 120


class UnsupportedFile(Exception):
    """扩展名不支持或文件为空。"""


class MissingDependency(Exception):
    """缺少解析该格式所需的可选依赖。"""


@dataclass
class Page:
    page: int | None
    text: str


def safe_filename(name: str) -> str:
    """只保留 basename，去掉路径分隔符与控制字符，防目录穿越。"""
    base = Path(name.replace("\\", "/")).name
    cleaned = "".join(ch for ch in base if ch.isprintable() and ch not in '<>:"|?*').strip()
    return (cleaned or "unnamed")[:MAX_NAME_LEN]


def _decode(raw: bytes) -> str:
    for enc in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _pdf_pages(raw: bytes) -> list[Page]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - 取决于环境
        raise MissingDependency("解析 PDF 需要 pypdf：pip install pypdf") from exc
    reader = PdfReader(io.BytesIO(raw))
    pages: list[Page] = []
    for idx, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        if text.strip():
            pages.append(Page(page=idx, text=text))
    return pages


def _docx_pages(raw: bytes) -> list[Page]:
    try:
        import docx
    except ImportError as exc:  # pragma: no cover
        raise MissingDependency("解析 DOCX 需要 python-docx：pip install python-docx") from exc
    document = docx.Document(io.BytesIO(raw))
    lines = [p.text for p in document.paragraphs if p.text.strip()]
    return [Page(page=None, text="\n".join(lines))] if lines else []


def load(filename: str, raw: bytes) -> list[Page]:
    ext = Path(safe_filename(filename)).suffix.lower()
    if ext not in SUPPORTED_EXT:
        supported = ", ".join(sorted(SUPPORTED_EXT))
        raise UnsupportedFile(f"不支持的文件类型 {ext or '(无扩展名)'}，当前支持：{supported}")
    if not raw:
        raise UnsupportedFile("文件为空")

    if ext == ".pdf":
        pages = _pdf_pages(raw)
    elif ext == ".docx":
        pages = _docx_pages(raw)
    else:
        pages = [Page(page=None, text=_decode(raw))]

    pages = [p for p in pages if p.text.strip()]
    if not pages:
        raise UnsupportedFile("未能从文件中提取到文本（可能是扫描件或纯图片）")
    return pages
