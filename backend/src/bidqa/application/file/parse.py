"""聊天附件解析（Phase 1+2）：PDF/TXT/MD → 临时上下文（不落库、不嵌入）。

边界（用户 2026-12-01 拍板）：
- 只做「用完即走」的临时上下文，绝不自动入知识库；
- **大文件不整塞、也不从头截断**：解析时只做「抽取 + 分块」（PDF=逐页、TXT/MD=段落块），
  存**全量块**；发送时再按问题用 BM25 选相关块、在字符预算内注入（见 select.py / refs.py）。
- 页范围（PDF，可选）：只解析指定页，作为精确缩小候选的备选；
- 扫描件（无文本层）空页复用 OCR 槽位；整档 0 正文 → 拒收引导入库；
- 解析/存储设**硬上限**（页数/字符）兜底防超长文档卡死，超限引导入库。

解析器只依赖 pdfplumber；不 import FastAPI，HTTP 映射在 api/files.py。
选段（BM25）在 select.py，jieba 惰性导入——导入本模块不拉起重依赖（导入守卫生效）。
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import pdfplumber

SUPPORTED_EXT = {".pdf": "pdf", ".txt": "txt", ".md": "md"}
PAGE_RANGE_RE = re.compile(r"^\s*(\d+)\s*(?:-\s*(\d+))?\s*$")
_OCR_DPI = 200
_BLANK_INK_RATIO = 0.002  # 渲染后非白像素占比低于此值 → 空白页，不浪费 OCR
_BLOCK_MAX_CHARS = 2_000  # TXT/MD 单块软上限（超长段落再按行切）


class FileParseError(ValueError):
    """可预期的解析失败（API 层映射 4001/4131；detail 供前端展示与补救）。"""

    def __init__(self, reason: str, message: str, **detail: Any):
        super().__init__(message)
        self.reason = reason
        self.detail = detail


@dataclass
class ParsedFile:
    """解析产物：全量分块（供发送时按问题选段），不含注入期截断。

    - blocks: [(序号, 全文)]——PDF 序号=页号，TXT/MD 序号=块号；
    - unit: page / block（前端展示单位；模型侧标记固定用「页/段」）；
    - pages_total: PDF=总页数，TXT/MD=总块数；
    - chars_total: 全量分块正文字符数（未截断口径）。
    """

    filename: str
    engine: str                       # pdf / txt / md
    unit: str = "page"                # page / block
    blocks: list[tuple[int, str]] = field(default_factory=list)
    pages_total: int = 1
    chars_total: int = 0
    store_truncated: bool = False     # 命中存储硬上限（尾部丢弃，安全阀）
    preview: str = ""
    ocr_pages: list[int] = field(default_factory=list)
    ocr_skipped_pages: list[int] = field(default_factory=list)
    ocr_failed_pages: list[int] = field(default_factory=list)

    def public(self) -> dict[str, Any]:
        """响应体（**不含 blocks 全文**；全文只存 RefStore，不返回前端）。"""
        return {
            "filename": self.filename,
            "engine": self.engine,
            "unit": self.unit,
            "pages_total": self.pages_total,
            "chars_total": self.chars_total,
            "store_truncated": self.store_truncated,
            "preview": self.preview,
            "ocr_pages": list(self.ocr_pages),
            "ocr_skipped_pages": list(self.ocr_skipped_pages),
            "ocr_failed_pages": list(self.ocr_failed_pages),
        }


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


def _parse_pdf(data: bytes, page_range: str | None, max_parse_pages: int,
               store_max_chars: int, ocr_page: Callable[[bytes], str] | None,
               ocr_max_pages: int) -> ParsedFile:
    stats: dict[str, list[int]] = {"ocr": [], "failed": [], "skipped": []}
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        pages_total = len(pdf.pages)
        if pages_total == 0:
            raise FileParseError("no_text", "PDF 没有页面", pages_total=0)
        selected = parse_page_range(page_range, pages_total, max_parse_pages)
        if selected is None:
            if pages_total > max_parse_pages:
                raise FileParseError(
                    "too_many_pages",
                    f"文件共 {pages_total} 页，超过聊天解析上限 {max_parse_pages} 页；"
                    "请指定页范围，或去入库后检索",
                    pages_total=pages_total, max_pages=max_parse_pages)
            selected = list(range(1, pages_total + 1))
        blocks: list[tuple[int, str]] = []
        used = 0
        store_truncated = False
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
            block_len = len(f"【第{n}页】\n") + len(body)
            if used + block_len > store_max_chars:  # 存储安全阀：尾部丢弃
                store_truncated = True
                break
            blocks.append((n, body))
            used += block_len
    if not any(body for _, body in blocks):
        configured = ocr_page is not None
        raise FileParseError(
            "scanned_pdf",
            ("未提取到文本（扫描页 OCR 未成功）；请将该文件入库后再检索" if configured
             else "未提取到文本（可能是扫描件）；请将该文件入库后再检索"),
            pages_used=selected, pages_total=pages_total, ocr_configured=configured,
            ocr_pages=stats["ocr"], ocr_failed_pages=stats["failed"],
            ocr_skipped_pages=stats["skipped"])
    chars_total = sum(len(body) for _, body in blocks)
    preview = next((body[:200] for _, body in blocks if body), "")
    return ParsedFile(filename="", engine="pdf", unit="page", blocks=blocks,
                      pages_total=pages_total, chars_total=chars_total,
                      store_truncated=store_truncated, preview=preview,
                      ocr_pages=stats["ocr"], ocr_skipped_pages=stats["skipped"],
                      ocr_failed_pages=stats["failed"])


def _split_blocks(text: str) -> list[str]:
    """TXT/MD → 段落块：按空行分段，超长段再按行累积切到 ~_BLOCK_MAX_CHARS；
    单行本身超长（无换行）时按字符硬切。"""
    blocks: list[str] = []
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if not para:
            continue
        cur = ""
        for line in para.splitlines() or [para]:
            while len(line) > _BLOCK_MAX_CHARS:  # 超长单行：按字符硬切
                if cur:
                    blocks.append(cur)
                    cur = ""
                blocks.append(line[:_BLOCK_MAX_CHARS])
                line = line[_BLOCK_MAX_CHARS:]
            if cur and len(cur) + len(line) + 1 > _BLOCK_MAX_CHARS:
                blocks.append(cur)
                cur = line
            else:
                cur = f"{cur}\n{line}" if cur else line
        if cur.strip():
            blocks.append(cur)
    return blocks or [text]


def _parse_text(text: str, engine: str, store_max_chars: int) -> ParsedFile:
    parts = _split_blocks(text)
    blocks: list[tuple[int, str]] = []
    used = 0
    store_truncated = False
    for i, body in enumerate(parts, start=1):
        label = f"【第{i}段】\n"
        if used + len(label) + len(body) > store_max_chars:
            store_truncated = True
            break
        blocks.append((i, body))
        used += len(label) + len(body)
    chars_total = sum(len(b) for _, b in blocks)
    preview = next((b[:200] for _, b in blocks if b), "")
    return ParsedFile(filename="", engine=engine, unit="block", blocks=blocks,
                      pages_total=len(blocks), chars_total=chars_total,
                      store_truncated=store_truncated, preview=preview)


def parse_file(filename: str, data: bytes, *, page_range: str | None = None,
               max_bytes: int = 5 * 1024 * 1024,
               max_parse_pages: int = 400,
               store_max_chars: int = 600_000,
               ocr_page: Callable[[bytes], str] | None = None,
               ocr_max_pages: int = 3) -> ParsedFile:
    """入口：扩展名分派 + 体积/硬上限校验。失败一律 FileParseError。

    不再在解析期按预算截断——全量分块存入 ParsedFile，注入预算由发送侧选段处理。
    """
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
        parsed = _parse_pdf(data, page_range, max_parse_pages, store_max_chars,
                            ocr_page, ocr_max_pages)
    else:
        text = _decode_text(data).strip()
        if not text:
            raise FileParseError("no_text", "文件没有正文", filename=name)
        parsed = _parse_text(text, engine, store_max_chars)
    parsed.filename = name
    return parsed
