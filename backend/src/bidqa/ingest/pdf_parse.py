"""F2 PDF 解析（docs/02）：三条通道按配置分派，统一落到 Markdown + 页码标记。

通道（`MINERU_API_KEY` 决定）：
- 真实 token → MinerU 精准 API（/api/v4，整档，版面/表格/扫描件强）
- 字面量 `FREE_KEY` → MinerU Agent 轻量 API（/api/v1/agent/parse，免 token，
  单文件 ≤10MB / ≤20 页；超限不提交，直接走本地）
- 留空 → 本地 pdfplumber 逐页

任何云端通道失败/超限都回退到本地 pdfplumber（degraded 如实标注）。本地逐页抽取时，
无文本层的页（扫描页）逐个送 OCR 槽位（`ocr_page` 由调用方注入，见 application/image/ocr）；
OCR 未配置/失败/超限如实记页号，不伪造文本。整档 0 文本 → 异常（调用方按拒收处理），
不再静默成功 0 块。

中间格式契约（MinerU→切分→payload.page 的数据契约）：Markdown + 页码标记 `<!-- page:N -->`。
另有纯文本直入 parse_txt：法规采集产物 cleaned.txt 复用同一契约（NIGHT-019）。
"""

from __future__ import annotations

import io
import os
import re
import time
import zipfile
from collections.abc import Callable
from typing import Any

import httpx
import pdfplumber

from bidqa.config import FREE_KEY

PAGE_MARK = "<!-- page:{n} -->"
_PAGE_MARK_RE = re.compile(r"<!--\s*page:(\d+)\s*-->")

_MINERU_BASE = "https://mineru.net/api/v4"
_MINERU_AGENT_BASE = "https://mineru.net/api/v1/agent/parse"
AGENT_MAX_BYTES = 10 * 1024 * 1024
AGENT_MAX_PAGES = 20
_BLANK_INK_RATIO = 0.002  # 渲染后非白像素占比低于此值 → 视为空白页，不浪费 OCR 调用


def page_mark(n: int) -> str:
    return PAGE_MARK.format(n=n)


def split_pages(markdown: str) -> list[tuple[int, str]]:
    """契约解析：页码标记 → [(页码, 该页文本)]（切分层据此写 payload.page）。"""
    marks = list(_PAGE_MARK_RE.finditer(markdown))
    pages: list[tuple[int, str]] = []
    for i, m in enumerate(marks):
        start = m.end()
        end = marks[i + 1].start() if i + 1 < len(marks) else len(markdown)
        pages.append((int(m.group(1)), markdown[start:end].strip()))
    return pages


# ── pdfplumber 本地兜底（纯 CPU 无模型）+ 空页 OCR ──
def _tables_markdown(page: Any) -> str:
    rows: list[str] = []
    for table in page.extract_tables() or []:
        rows.extend("| " + " | ".join((cell or "").replace("\n", " ")
                                      for cell in row) + " |" for row in table)
    return "\n".join(rows)


def _ink_ratio(img: Any) -> float:
    """渲染图非白像素占比（64×64 灰度直方图；纯 CPU，用于跳过空白页）。"""
    hist = img.convert("L").resize((64, 64)).histogram()
    return sum(hist[:240]) / 4096.0


def _ocr_page_body(page: Any, page_no: int, ocr_page: Callable[[bytes], str],
                   dpi: int, stats: dict[str, list[int]]) -> str:
    """空页 → 渲染 JPEG → OCR 槽位；任何一步不成功都留空并记页号。"""
    try:
        img = page.to_image(resolution=dpi).original
    except Exception:
        stats["ocr_failed_pages"].append(page_no)
        return ""
    if _ink_ratio(img) < _BLANK_INK_RATIO:
        stats["blank_pages"].append(page_no)
        return ""
    try:
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="JPEG", quality=85)
        text = str(ocr_page(buf.getvalue()) or "").strip()
    except Exception:
        stats["ocr_failed_pages"].append(page_no)
        return ""
    if not text:
        stats["ocr_failed_pages"].append(page_no)
        return ""
    stats["ocr_pages"].append(page_no)
    return text


def _pdfplumber_parse(path: str, *, ocr_page: Callable[[bytes], str] | None = None,
                      max_ocr_pages: int = 100, dpi: int = 200) -> dict[str, Any]:
    """逐页抽取；无文本层的页交 OCR。整档无任何正文 → RuntimeError（拒收）。"""
    parts: list[str] = []
    bodies: list[str] = []
    stats: dict[str, list[int]] = {"ocr_pages": [], "ocr_failed_pages": [],
                                   "ocr_skipped_pages": [], "blank_pages": [],
                                   "empty_pages": []}
    ocr_budget = max_ocr_pages if (ocr_page is not None and max_ocr_pages > 0) else 0
    with pdfplumber.open(path) as pdf:
        for i, page in enumerate(pdf.pages, start=1):
            text = (page.extract_text() or "").strip()
            tables = _tables_markdown(page).strip()
            body = "\n\n".join(c for c in (text, tables) if c.strip())
            if not body:  # 无文本层：扫描页 / 空白页
                stats["empty_pages"].append(i)
                if ocr_page is None or ocr_budget <= 0:
                    pass  # 未配置 OCR 或已关闭：如实留空
                elif len(stats["ocr_pages"]) + len(stats["ocr_failed_pages"]) >= ocr_budget:
                    stats["ocr_skipped_pages"].append(i)
                else:
                    body = _ocr_page_body(page, i, ocr_page, dpi, stats)
            bodies.append(body)
            parts.append(f"{page_mark(i)}\n{body}")
    if not any(b.strip() for b in bodies):
        raise RuntimeError(f"PDF 无可提取文本（可能为纯扫描件；请配置 OCR 槽位或 MinerU）: {path}")
    engine = "pdfplumber+ocr" if stats["ocr_pages"] else "pdfplumber"
    return {"markdown": "\n\n".join(parts), "engine": engine, **stats}


def _local_parse(path: str, ocr_page: Callable[[bytes], str] | None,
                 max_ocr_pages: int, dpi: int, degraded: str = "") -> dict[str, Any]:
    """本地通道 + 降级标注合成（云端回退 / OCR 失败 / OCR 超限）。"""
    result = _pdfplumber_parse(path, ocr_page=ocr_page,
                               max_ocr_pages=max_ocr_pages, dpi=dpi)
    notes = [degraded] if degraded else []
    if result["ocr_failed_pages"]:
        notes.append(f"ocr_failed: pages {result['ocr_failed_pages']}")
    if result["ocr_skipped_pages"]:
        notes.append(f"ocr_skipped: pages {result['ocr_skipped_pages']} "
                     f"(max_ocr_pages={max_ocr_pages})")
    if notes:
        result["degraded"] = "; ".join(notes)
    return result


# ── MinerU 精准 API（申请上传链接 → PUT → 轮询 → zip 内 full.md）──
def _mineru_parse(path: str, api_key: str, timeout: float = 120.0,
                  poll_interval: float = 3.0) -> dict[str, Any]:
    file_name = path.replace("\\", "/").rsplit("/", 1)[-1]
    headers = {"Authorization": f"Bearer {api_key}"}
    with httpx.Client(timeout=30.0, trust_env=False) as client:
        resp = client.post(f"{_MINERU_BASE}/file-urls/batch", headers=headers, json={
            "enable_formula": True, "language": "ch",
            "files": [{"name": file_name}],
        })
        if resp.status_code != 200:
            raise RuntimeError(f"MinerU 申请上传链接失败: HTTP {resp.status_code}")
        data = resp.json()["data"]
        batch_id, upload_url = data["batch_id"], data["file_urls"][0]

        with open(path, "rb") as f:
            put = client.put(upload_url, content=f.read())
        if put.status_code not in (200, 201):
            raise RuntimeError(f"MinerU 上传失败: HTTP {put.status_code}")

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            poll = client.get(f"{_MINERU_BASE}/extract-results/batch/{batch_id}",
                              headers=headers)
            if poll.status_code == 200:
                item = poll.json()["data"]["extract_result"][0]
                if item.get("state") == "done":
                    zip_url = item["full_zip_url"]
                    break
                if item.get("state") == "failed":
                    raise RuntimeError(f"MinerU 解析失败: {item.get('err_msg')}")
            time.sleep(poll_interval)
        else:
            raise RuntimeError("MinerU 轮询超时")

        archive = client.get(zip_url)
        if archive.status_code != 200:
            raise RuntimeError(f"MinerU 结果下载失败: HTTP {archive.status_code}")
        with zipfile.ZipFile(io.BytesIO(archive.content)) as zf:
            md_name = next(n for n in zf.namelist() if n.endswith(".md"))
            markdown = zf.read(md_name).decode("utf-8")
    # MinerU 的 md 无页码标记 → 由 content_list 补记不可行（zip 里无分页）；
    # 契约统一：整档按单页标记处理，页码由 content_list.json 的 page_idx 在此不可得时保持缺省。
    if not _PAGE_MARK_RE.search(markdown):
        markdown = f"{page_mark(1)}\n{markdown}"
    return {"markdown": markdown, "engine": "mineru"}


# ── MinerU Agent 轻量 API（免 token，单文件 ≤10MB / ≤20 页）──
def _agent_json(resp: httpx.Response, what: str) -> dict[str, Any]:
    if resp.status_code != 200:
        raise RuntimeError(f"MinerU Agent {what}失败: HTTP {resp.status_code}")
    try:
        body = resp.json()
    except ValueError:
        raise RuntimeError(f"MinerU Agent {what}失败: 响应非 JSON") from None
    if body.get("code") != 0:
        raise RuntimeError(f"MinerU Agent {what}失败: code={body.get('code')} "
                           f"{str(body.get('msg') or '')[:120]}")
    return body.get("data") or {}


def _agent_gate(path: str) -> tuple[bool, str, bool]:
    """Agent 前置门禁 → (是否可提交, 跳过原因, 是否扫描件[决定 is_ocr])。

    便宜检查在前：先看文件大小，再开 PDF 数页数 + 抽样前 3 页判文本层。
    数页失败（损坏文件）→ 不提交，回退本地由 pdfplumber 报真实错误。
    """
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        return False, f"stat: {exc}", False
    if size > AGENT_MAX_BYTES:
        return False, f"size {size}B > {AGENT_MAX_BYTES}B", False
    try:
        with pdfplumber.open(path) as pdf:
            pages = len(pdf.pages)
            sample = "\n".join((p.extract_text() or "") for p in pdf.pages[:3])
    except Exception as exc:
        return False, f"open: {type(exc).__name__}", False
    if pages > AGENT_MAX_PAGES:
        return False, f"pages {pages} > {AGENT_MAX_PAGES}", False
    return True, "", len(sample.strip()) < 20  # 前 3 页几乎无文字 → 按扫描件提 OCR


def _mineru_agent_parse(path: str, *, is_ocr: bool = False, timeout: float = 120.0,
                        poll_interval: float = 3.0) -> dict[str, Any]:
    file_name = path.replace("\\", "/").rsplit("/", 1)[-1]
    payload: dict[str, Any] = {"file_name": file_name, "language": "ch",
                               "enable_table": True, "enable_formula": True}
    if is_ocr:
        payload["is_ocr"] = True
    with httpx.Client(timeout=30.0, trust_env=False) as client:  # 免 token，无 Authorization
        data = _agent_json(client.post(f"{_MINERU_AGENT_BASE}/file", json=payload), "申请上传链接")
        task_id, upload_url = data["task_id"], data["file_url"]
        with open(path, "rb") as f:
            put = client.put(upload_url, content=f.read())
        if put.status_code not in (200, 201):
            raise RuntimeError(f"MinerU Agent 上传失败: HTTP {put.status_code}")

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            item = _agent_json(client.get(f"{_MINERU_AGENT_BASE}/{task_id}"), "轮询")
            state = item.get("state")
            if state == "done":
                markdown_url = item.get("markdown_url")
                if not markdown_url:
                    raise RuntimeError("MinerU Agent 完成但无 markdown_url")
                break
            if state == "failed":
                raise RuntimeError(f"MinerU Agent 解析失败: {item.get('err_code')} "
                                   f"{item.get('err_msg')}")
            time.sleep(poll_interval)
        else:
            raise RuntimeError("MinerU Agent 轮询超时")

        md = client.get(markdown_url)
        if md.status_code != 200:
            raise RuntimeError(f"MinerU Agent 结果下载失败: HTTP {md.status_code}")
        markdown = md.text
    # Agent 输出仅整档 Markdown，无页级信息 → 与精准通道一致补单页标记
    if not _PAGE_MARK_RE.search(markdown):
        markdown = f"{page_mark(1)}\n{markdown}"
    return {"markdown": markdown, "engine": "mineru-agent"}


def _ensure_extractable(result: dict[str, Any], path: str) -> dict[str, Any]:
    """云端通道返回空正文 → 与本地通道同口径拒收（不静默成功 0 块）。"""
    if not any(text.strip() for _, text in split_pages(result["markdown"])):
        raise RuntimeError(f"PDF 无可提取文本（可能为纯扫描件；请配置 OCR 槽位或 MinerU）: {path}")
    return result


def parse_pdf(path: str, api_key: str | None = None, *,
              ocr_page: Callable[[bytes], str] | None = None,
              max_ocr_pages: int = 100, dpi: int = 200) -> dict[str, Any]:
    """入口：按 `MINERU_API_KEY` 分派三通道，失败/超限回退本地（如实记 engine/degraded）。

    ocr_page：本地通道的空页 OCR 注入缝（JPEG 字节 → 文本）；None=不做 OCR。
    """
    key = (api_key or "").strip()
    if key and key.upper() != FREE_KEY:
        try:
            return _ensure_extractable(_mineru_parse(path, key), path)
        except Exception as exc:
            return _local_parse(path, ocr_page, max_ocr_pages, dpi,
                                degraded=f"mineru_fallback: {exc}")
    if key:  # FREE_KEY：Agent 轻量通道，先过大小/页数门禁
        eligible, reason, is_ocr = _agent_gate(path)
        if eligible:
            try:
                return _ensure_extractable(_mineru_agent_parse(path, is_ocr=is_ocr), path)
            except Exception as exc:
                return _local_parse(path, ocr_page, max_ocr_pages, dpi,
                                    degraded=f"mineru_agent_fallback: {exc}")
        return _local_parse(path, ocr_page, max_ocr_pages, dpi,
                            degraded=f"mineru_agent_skipped: {reason}")
    return _local_parse(path, ocr_page, max_ocr_pages, dpi)


# ── 纯文本直入（法规采集产物 cleaned.txt；头部两种变体：横幅行可省）──
_META_BANNER_RE = re.compile(r"【语料元数据")
_META_KEY_RE = re.compile(r"^[^\s：:]{1,30}[：:]")  # 「键：值」标注行
_META_SEP_RE = re.compile(r"^[─━—=_\-]{5,}\s*$")  # 头部分隔线
_META_MAX_LINES = 32  # 头部行数上限：防退化文件把正文整段吃掉


def strip_meta_header(text: str) -> str:
    """剥离采集头部：从首个标注行到首个分隔线（含）。

    识别规则：首个非空行命中【语料元数据】横幅或「键：值」即进入头部模式，
    逐行吞掉标注行/空行，遇分隔线连它一起止；无分隔线则在首个非标注行止
    （不越过正文）。未命中头部特征 → 原样返回。
    """
    lines = text.splitlines()
    i = 0
    while i < len(lines) and not lines[i].strip():
        i += 1
    if i >= len(lines) or not (_META_BANNER_RE.search(lines[i])
                               or _META_KEY_RE.match(lines[i])):
        return text
    start = i
    while i < len(lines) and i - start < _META_MAX_LINES:
        line = lines[i]
        if _META_SEP_RE.match(line):
            i += 1
            break
        if (_META_BANNER_RE.search(line) or _META_KEY_RE.match(line)
                or not line.strip()):
            i += 1
            continue
        break  # 非标注行：止步，正文自此处保留
    return "\n".join(lines[i:]).strip()


def parse_txt(path: str) -> dict[str, Any]:
    """纯文本直入：剥元数据头 → 整篇单页标记（NIGHT-019）。

    页码口径与 MinerU 兜底一致：txt 无真实分页，整档按 page:1 处理；
    块级切分（第X章/第X条/兜底段落）由 enhance_split.split_text 完成。
    正文剥空（空文件/仅剩元数据头）→ ValueError（调用方按解析失败拒收）。
    """
    with open(path, encoding="utf-8-sig") as f:
        body = strip_meta_header(f.read())
    if not body.strip():
        raise ValueError(f"纯文本无正文（空文件或仅剩元数据头）: {path}")
    return {"markdown": f"{page_mark(1)}\n{body}", "engine": "txt"}