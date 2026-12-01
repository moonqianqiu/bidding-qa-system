"""聊天附件解析（Phase 1）：PDF/TXT/MD → 临时上下文文本（不落库、不嵌入）。

边界（用户 2026-12-01 拍板）：
- 只做「用完即走」的临时上下文，绝不自动入知识库；
- 先给页范围，再显式截断：页数超限不静默取前 N 页，必须由调用方传 `page_range`；
- 字符超限在页/行边界截断，`truncated=true` 如实上报；
- 扫描件（无文本层）第一版不支持，明确报错并引导走入库。

解析器只依赖 pdfplumber；不 import FastAPI，HTTP 映射在 api/files.py。
"""

from __future__ import annotations

import io
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import pdfplumber

SUPPORTED_EXT = {".pdf": "pdf", ".txt": "txt", ".md": "md"}
PAGE_RANGE_RE = re.compile(r"^\s*(\d+)\s*(?:-\s*(\d+))?\s*$")
_OCR_DPI = 200
_BLANK_INK_RATIO = 0.002  # 渲染后非白像素占比低于此值 → 空白页，不浪费 OCR


class FileParseError(ValueError):
    """可预期的解析失败（API 层映射 4001/4131；detail 供前端展示与补救）。"""

    def __init__(self, reason: str, message: str, **detail: Any):
        super().__init__(message)
        self.reason = reason
        self.detail = detail


@dataclass
class ParsedFile:
    text: str                       # 注入 prompt 的正文（PDF 带【第N页】标记）
    filename: str
    engine: str                     # pdf / txt / md
    pages_used: list[int] = field(default_factory=list)
    pages_total: int = 1
    chars_used: int = 0
    chars_total: int = 0
    truncated: bool = False
    preview: str = ""
    ocr_pages: list[int] = field(default_factory=list)
    ocr_skipped_pages: list[int] = field(default_factory=list)
    ocr_failed_pages: list[int] = field(default_factory=list)

    def public(self) -> dict[str, Any]:
        """响应体（不含全文；全文只存 RefStore）。"""
        data = asdict(self)
        data.pop("text")
        return data


def parse_page_range(spec: str | None, pages_total: int, max_pages: int) -> list[int] | None:
    """解析 `1-10` / `3`；None=未指定。超出总页数/单次上限 → FileParseError。"""
    if not spec or not spec.strip():
        return None
    m = PAGE_RANGE_RE.match(spec)
    if not m:
        raise FileParseError("invalid_page_range", "页范围格式应为 1-10 或单页 3",
                             page_range=spec)
    start = int(m.group(1))
    end = int(m.group(2) or start)
    if start < 1 or end < start or end > pages_total:
        raise FileParseError("invalid_page_range",
                             f"页范围超出文件页数（共 {pages_total} 页）",
                             page_range=spec, pages_total=pages_total)
    if end - start + 1 > max_pages:
        raise FileParseError(
            "too_many_pages",
            f"单次最多解析 {max_pages} 页（当前选了 {end - start + 1} 页）",
            pages_total=pages_total, max_pages=max_pages, requested=end - start + 1)
    return list(range(start, end + 1))


def _decode_text(data: bytes) -> str:
    for enc in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise FileParseError("unsupported_encoding", "文本编码无法识别（请用 UTF-8/GBK）")


def _cut(text: str, limit: int) -> tuple[str, bool]:
    """在行边界截断；切点太靠前则硬截（避免把一段切成极短碎片）。"""
    if len(text) <= limit:
        return text, False
    cut = text.rfind("\n", 0, limit)
    if cut < limit * 0.5:
        cut = limit
    return text[:cut].rstrip(), True


def _page_body(page: Any) -> str:
    """单页文本 + 表格（表格按 Markdown 行保留）。"""
    chunks = [(page.extract_text() or "").strip()]
    rows: list[str] = []
    for table in page.extract_tables() or []:
        rows.extend("| " + " | ".join((cell or "").replace("\n", " ")
                                      for cell in row) + " |" for row in table)
    if rows:
        chunks.append("\n".join(rows))
    return "\n\n".join(c for c in chunks if c.strip())


def _ink_ratio(img: Any) -> float:
    """渲染图非白像素占比（64×64 灰度直方图；用于跳过空白页）。"""
    hist = img.convert("L").resize((64, 64)).histogram()
    return sum(hist[:240]) / 4096.0


def _ocr_empty_page(page: Any, page_no: int, ocr_page: Callable[[bytes], str],
                    stats: dict[str, list[int]]) -> str:
    """无文本层页 → 渲染 JPEG → OCR；失败/空白留空并记页号（不伪造文本）。"""
    try:
        img = page.to_image(resolution=_OCR_DPI).original
    except Exception:
        stats["failed"].append(page_no)
        return ""
    if _ink_ratio(img) < _BLANK_INK_RATIO:
        return ""  # 空白页：留空但不计失败（builder 写「空白页」标记）
    try:
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="JPEG", quality=85)
        text = str(ocr_page(buf.getvalue()) or "").strip()
    except Exception:
        stats["failed"].append(page_no)
        return ""
    if not text:
        stats["failed"].append(page_no)
        return ""
    stats["ocr"].append(page_no)
    return text


def _parse_pdf(data: bytes, page_range: str | None, max_pages: int,
               max_chars: int, ocr_page: Callable[[bytes], str] | None,
               ocr_max_pages: int) -> ParsedFile:
    stats: dict[str, list[int]] = {"ocr": [], "failed": [], "skipped": []}
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        pages_total = len(pdf.pages)
        if pages_total == 0:
            raise FileParseError("no_text", "PDF 没有页面", pages_total=0)
        selected = parse_page_range(page_range, pages_total, max_pages)
        if selected is None:
            if pages_total > max_pages:
                raise FileParseError(
                    "too_many_pages",
                    f"文件共 {pages_total} 页，超过单次上限 {max_pages} 页；请指定页范围",
                    pages_total=pages_total, max_pages=max_pages)
            selected = list(range(1, pages_total + 1))
        bodies: list[tuple[int, str]] = []
        attempts = 0
        for n in selected:
            page = pdf.pages[n - 1]
            body = _page_body(page)
            if not body:  # 无文本层：扫描页 / 空白页
                if ocr_page is not None and attempts < ocr_max_pages:
                    attempts += 1
                    body = _ocr_empty_page(page, n, ocr_page, stats)
                else:
                    stats["skipped"].append(n)
            bodies.append((n, body))
    if not any(body for _, body in bodies):
        configured = ocr_page is not None
        raise FileParseError(
            "scanned_pdf",
            ("未提取到文本（扫描页 OCR 未成功）；请将该文件入库后再检索" if configured
             else "未提取到文本（可能是扫描件）；请将该文件入库后再检索"),
            pages_used=selected, pages_total=pages_total, ocr_configured=configured,
            ocr_pages=stats["ocr"], ocr_failed_pages=stats["failed"],
            ocr_skipped_pages=stats["skipped"])
    skipped = set(stats["skipped"])
    failed = set(stats["failed"])
    chars_total = sum(len(body) for _, body in bodies)
    parts: list[str] = []
    pages_used: list[int] = []
    used = 0
    truncated = False
    for n, body in bodies:
        label = f"【第{n}页】\n"
        if body:
            content = body
        elif n in skipped:
            content = "（本页无可提取文本；OCR 页数上限已到，请入库查看）"
        elif n in failed:
            content = "（本页无可提取文本；OCR 未成功）"
        else:
            content = "（本页无可提取文本，可能为扫描页）"
        block = label + content
        if used + len(block) > max_chars:
            remain = max_chars - used - len(label)
            content, _ = _cut(content, max(0, remain))
            block = label + content
            truncated = True
        parts.append(block)
        pages_used.append(n)
        used += len(block)
        if truncated:
            break
    text = "\n\n".join(parts)
    return ParsedFile(text=text, filename="", engine="pdf", pages_used=pages_used,
                      pages_total=pages_total, chars_used=len(text),
                      chars_total=chars_total, truncated=truncated,
                      preview=text[:200], ocr_pages=stats["ocr"],
                      ocr_skipped_pages=stats["skipped"],
                      ocr_failed_pages=stats["failed"])


def parse_file(filename: str, data: bytes, *, page_range: str | None = None,
               max_pages: int = 10, max_chars: int = 10_000,
               max_bytes: int = 5 * 1024 * 1024,
               ocr_page: Callable[[bytes], str] | None = None,
               ocr_max_pages: int = 3) -> ParsedFile:
    """入口：扩展名分派 + 体积/页数/字符三重限额。失败一律 FileParseError。"""
    name = Path(filename.replace("\\", "/")).name
    ext = Path(name).suffix.lower()
    engine = SUPPORTED_EXT.get(ext)
    if engine is None:
        raise FileParseError("unsupported_type",
                             "仅支持 PDF / TXT / MD 文件", filename=name)
    if len(data) > max_bytes:
        raise FileParseError("too_large", f"文件超过 {max_bytes // (1024 * 1024)}MB 上限",
                             max_bytes=max_bytes, size=len(data))
    if not data:
        raise FileParseError("empty_file", "文件为空", filename=name)
    if engine == "pdf":
        parsed = _parse_pdf(data, page_range, max_pages, max_chars,
                        ocr_page, ocr_max_pages)
    else:
        text = _decode_text(data).strip()
        if not text:
            raise FileParseError("no_text", "文件没有正文", filename=name)
        chars_total = len(text)
        text, truncated = _cut(text, max_chars)
        parsed = ParsedFile(text=text, filename=name, engine=engine,
                            pages_used=[1], pages_total=1,
                            chars_used=len(text), chars_total=chars_total,
                            truncated=truncated, preview=text[:200])
    parsed.filename = name
    parsed.preview = parsed.text[:200]
    return parsed