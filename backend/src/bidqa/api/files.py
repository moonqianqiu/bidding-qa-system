"""POST /api/files/parse（docs/01 §3.x）：聊天附件解析 → file_ref（临时上下文）。

业务在 application/file（parse/refs）；本层只做体积/base64 校验、限额注入与错误映射。
边界：不落库、不嵌入；游客被中间件 403 拦在前面；全文只存 RefStore，不返回前端。
"""

from __future__ import annotations

import base64
import binascii
import logging
import queue
import threading
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from bidqa.api.deps import rate_limited_429
from bidqa.api.ratelimit import rate_identity
from bidqa.application.file.refs import get_file_ref_store
from bidqa.config import get_settings
from bidqa.errors import (EC_PAYLOAD_TOO_LARGE, EC_SOURCE_DEGRADED,
                          EC_VALIDATION, error_body)

logger = logging.getLogger("bidqa.api.files")

router = APIRouter()

MAX_FILE_B64_CHARS = 8_000_000  # 5MB 原文 ≈ 6.7M base64；留余量，真实体积由解析层再校验
_OCR_SLOTS = threading.BoundedSemaphore(2)  # 进程内 OCR 并发上限（单进程约定）


class FileParseRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=200)
    content_base64: str = Field(min_length=4, max_length=MAX_FILE_B64_CHARS + 64)
    page_range: str | None = Field(default=None, max_length=32)  # "1-10" / "3"；PDF 专用


def _bad(message: str, detail: dict[str, Any]) -> JSONResponse:
    return JSONResponse(status_code=400,
                        content=error_body(EC_VALIDATION, message, detail=detail))


@router.post("/api/files/parse")
def parse_attachment(payload: FileParseRequest, request: Request,
                     settings: Any = Depends(get_settings)) -> Any:
    from bidqa.obs.logs import note_request

    def _note(status: int) -> None:
        note_request("/api/files/parse", status)

    limiter, bucket = rate_identity(request, settings)
    allowed, retry_after = limiter.check(bucket)
    if not allowed:
        _note(429)
        return rate_limited_429(retry_after)
    if len(payload.content_base64) > MAX_FILE_B64_CHARS:
        _note(413)
        return JSONResponse(
            status_code=413,
            content=error_body(EC_PAYLOAD_TOO_LARGE, "文件体积超限",
                               detail={"max_base64_chars": MAX_FILE_B64_CHARS}))
    try:
        data = base64.b64decode(payload.content_base64, validate=True)
    except (binascii.Error, ValueError):
        _note(400)
        return _bad("文件内容不是合法 base64", {"reason": "invalid_base64"})
    name = Path(payload.filename.replace("\\", "/")).name
    if not name:
        _note(400)
        return _bad("文件名非法", {"reason": "invalid_filename"})
    from bidqa.application.file.parse import FileParseError, parse_file  # 惰性：启动不拉 pdfplumber
    from bidqa.application.image.ocr import build_page_ocr

    base_ocr = build_page_ocr()  # 扫描页 OCR；槽位未配置=None（解析层如实报扫描件）
    ocr_page = None
    if base_ocr is not None:
        def ocr_page(jpeg: bytes) -> str:
            if not _OCR_SLOTS.acquire(timeout=5):  # 只给 OCR 页占并发额度
                raise RuntimeError("OCR 并发繁忙")
            try:
                return base_ocr(jpeg)
            finally:
                _OCR_SLOTS.release()

    def _run() -> Any:
        return parse_file(
            name, data, page_range=payload.page_range,
            max_bytes=settings.CHAT_FILE_MAX_MB * 1024 * 1024,
            max_parse_pages=settings.CHAT_FILE_PARSE_MAX_PAGES,
            store_max_chars=settings.CHAT_FILE_STORE_MAX_CHARS,
            ocr_page=ocr_page,
            ocr_max_pages=settings.CHAT_FILE_OCR_MAX_PAGES,
        )

    def _with_timeout(fn: Any, timeout: float) -> Any:
        """守护线程 + 队列超时：不阻塞请求线程；超时后后台线程自行结束。"""
        box: queue.Queue = queue.Queue(maxsize=1)

        def _worker() -> None:
            try:
                box.put(("ok", fn()))
            except BaseException as exc:  # 异常原样带回请求线程
                box.put(("err", exc))

        threading.Thread(target=_worker, daemon=True).start()
        try:
            kind, payload = box.get(timeout=timeout)
        except queue.Empty:
            raise FileParseError(
                "timeout", f"文件解析超时（>{timeout:.0f}s），请缩小页范围或入库",
                timeout=timeout) from None
        if kind == "err":
            raise payload
        return payload

    try:
        parsed = _with_timeout(_run, settings.CHAT_FILE_PARSE_TIMEOUT_SECONDS)
    except FileParseError as exc:
        if exc.reason == "too_large":
            status, code = 413, EC_PAYLOAD_TOO_LARGE
        elif exc.reason == "timeout":
            status, code = 503, EC_SOURCE_DEGRADED
        else:
            status, code = 400, EC_VALIDATION
        _note(status)
        return JSONResponse(status_code=status,
                            content=error_body(code, str(exc),
                                               detail={"reason": exc.reason,
                                                       **exc.detail}))
    except Exception as exc:  # 损坏/加密 PDF 等：按用户输入错误处理，不抛 500
        logger.warning("文件解析失败 name=%s type=%s", name, type(exc).__name__)
        _note(400)
        return _bad("文件解析失败（可能已损坏或加密）", {"reason": "parse_error"})
    ref = get_file_ref_store().put(parsed)
    logger.info("file_ref=%s name=%s engine=%s blocks=%s/%s chars=%s store_cut=%s "
                "ocr=%s skipped=%s", ref, name, parsed.engine,
                len(parsed.blocks), parsed.pages_total, parsed.chars_total,
                parsed.store_truncated, len(parsed.ocr_pages),
                parsed.ocr_skipped_pages)
    _note(200)
    # 预算 ≤ 单文件字符上限时整段注入，否则发送时按问题选页（前端据此给提示）
    return {"file_ref": ref, **parsed.public(),
            "select_by_query": parsed.chars_total > settings.CHAT_FILE_MAX_CHARS}