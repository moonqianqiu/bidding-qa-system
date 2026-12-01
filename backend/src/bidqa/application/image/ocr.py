"""OCR 通道（docs/01 §3.1，v2.3 双通道）：高分辨率原件 → 纯文本提取。

只做一次多模态调用；槽位选择/失败兜底/包装语义在 analyze.py。
另提供 F2 入库用的空页 OCR 注入缝 `build_page_ocr`：PDF 渲染出的 JPEG 字节
→ 文档版 Markdown（与 pdfplumber 通道同构），调用方（CLI/Web 入库）把它传给
`ingest.pdf_parse.parse_pdf(ocr_page=...)`，解析层不反向依赖 application。
"""

from __future__ import annotations

import base64
from collections.abc import Callable

from bidqa.application.image import prompts
from bidqa.clients.chat_factory import build_ocr

_JPEG_DATA_URL = "data:image/jpeg;base64,"


def ocr_extract(client, data_url: str) -> str:
    """OCR 槽位解析原件（temperature 0——提取要逐字稳定，不要创造性）。

    上游异常原样抛出（analyze 统一处理：auto 兜底 / 手动转 5031）。
    """
    return str(client.chat(prompts.ocr_messages(data_url), temperature=0.0)).strip()


def ocr_document(client, data_url: str) -> str:
    """文档版 OCR（F2 入库）：要求 Markdown 结构，temperature 0。"""
    return str(client.chat(prompts.ingest_ocr_messages(data_url), temperature=0.0)).strip()


def build_page_ocr() -> Callable[[bytes], str] | None:
    """空页 OCR 注入缝：JPEG 字节 → Markdown 文本；OCR 槽位未配置 → None（不 OCR）。

    与 `/api/vision` 共用同一 OCR 槽位（VISION 不参与）；上游异常原样抛出，
    由 `pdf_parse._ocr_page_body` 逐页捕获并记页号。
    """
    client = build_ocr()
    if client is None:
        return None

    def _ocr(jpeg: bytes) -> str:
        data_url = _JPEG_DATA_URL + base64.b64encode(jpeg).decode()
        return ocr_document(client, data_url)

    return _ocr
