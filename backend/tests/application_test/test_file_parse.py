"""聊天附件解析（Phase 1）：PDF/TXT/MD、页范围、显式截断、扫描件拒绝 + file_ref 生命周期。"""

from __future__ import annotations

import io
import time

import pytest
from PIL import Image, ImageDraw

from bidqa.application.file.parse import FileParseError, ParsedFile, parse_file
from bidqa.application.file.refs import FileRefStore, file_context_block


def _build_pdf(pages: list[str]) -> bytes:
    """最小多页 PDF（Helvetica 拉丁文本；xref 完整，pdfminer 可解析）。"""
    n = len(pages)
    font_id = 3 + 2 * n
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(n))
    objs: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode(),
    ]
    for i, text in enumerate(pages):
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
        page_id, content_id = 3 + 2 * i, 4 + 2 * i
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Contents {content_id} 0 R /Resources << /Font << /F1 {font_id} 0 R >> >> >>"
            .encode())
        objs.append(b"<< /Length " + str(len(stream)).encode()
                    + b" >>\nstream\n" + stream + b"\nendstream")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode() + b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF").encode()
    return bytes(out)


# ── TXT / MD ──
def test_txt_utf8_roundtrip() -> None:
    parsed = parse_file("a.txt", "招标文件正文".encode("utf-8"))
    assert parsed.engine == "txt" and parsed.pages_used == [1]
    assert parsed.text == "招标文件正文" and parsed.truncated is False


def test_txt_gb18030_fallback() -> None:
    parsed = parse_file("a.txt", "招标投标法".encode("gb18030"))
    assert parsed.text == "招标投标法"  # UTF-8 失败后按 GB18030 兜底


def test_txt_truncation_is_explicit() -> None:
    parsed = parse_file("a.txt", ("甲" * 30).encode(), max_chars=10)
    assert parsed.truncated is True
    assert parsed.chars_total == 30 and parsed.chars_used <= 10


def test_md_supported() -> None:
    assert parse_file("a.md", b"# title\nbody").engine == "md"


# ── PDF ──
def test_pdf_pages_and_markers() -> None:
    parsed = parse_file("a.pdf", _build_pdf(["Alpha", "Beta"]))
    assert parsed.engine == "pdf" and parsed.pages_total == 2
    assert parsed.pages_used == [1, 2]
    assert "【第1页】" in parsed.text and "Alpha" in parsed.text
    assert "【第2页】" in parsed.text and "Beta" in parsed.text


def test_pdf_page_range_selects_pages() -> None:
    parsed = parse_file("a.pdf", _build_pdf(["Alpha", "Beta", "Gamma"]), page_range="2")
    assert parsed.pages_used == [2]
    assert "Beta" in parsed.text and "Alpha" not in parsed.text
    assert parsed.pages_total == 3  # 总页数如实上报


def test_pdf_too_many_pages_requires_range() -> None:
    with pytest.raises(FileParseError) as exc:
        parse_file("a.pdf", _build_pdf(["A", "B", "C"]), max_pages=2)
    assert exc.value.reason == "too_many_pages"
    assert exc.value.detail["pages_total"] == 3 and exc.value.detail["max_pages"] == 2


def test_pdf_range_exceeding_cap_rejected() -> None:
    with pytest.raises(FileParseError) as exc:
        parse_file("a.pdf", _build_pdf(["A", "B", "C"]), page_range="1-3", max_pages=2)
    assert exc.value.reason == "too_many_pages"


def test_pdf_invalid_range_rejected() -> None:
    with pytest.raises(FileParseError) as exc:
        parse_file("a.pdf", _build_pdf(["A", "B"]), page_range="9-10")
    assert exc.value.reason == "invalid_page_range"


def test_pdf_char_truncation_stops_at_page_boundary() -> None:
    parsed = parse_file("a.pdf", _build_pdf(["A" * 200, "B" * 200]), max_chars=120)
    assert parsed.truncated is True
    assert parsed.pages_used == [1]
    assert parsed.chars_used <= 120 and parsed.chars_total > 120


def test_scanned_pdf_rejected() -> None:
    image = Image.new("RGB", (240, 240), "white")
    buf = io.BytesIO()
    image.save(buf, "PDF")  # 纯图片 PDF：无文本层
    with pytest.raises(FileParseError) as exc:
        parse_file("scan.pdf", buf.getvalue())
    assert exc.value.reason == "scanned_pdf"


def _scanned_pdf(pages: int = 1, ink: bool = True) -> bytes:
    images = []
    for _ in range(pages):
        img = Image.new("RGB", (300, 200), "white")
        if ink:
            ImageDraw.Draw(img).rectangle([10, 10, 120, 90], fill="black")
        images.append(img)
    buf = io.BytesIO()
    images[0].save(buf, "PDF", save_all=True, append_images=images[1:])
    return buf.getvalue()


def test_scanned_pdf_ocr_fills_page() -> None:
    calls: list[bytes] = []
    parsed = parse_file("scan.pdf", _scanned_pdf(),
                        ocr_page=lambda b: calls.append(b) or "OCR 识别文本")
    assert parsed.ocr_pages == [1] and "OCR 识别文本" in parsed.text
    assert calls and calls[0].startswith(b"\xff\xd8")  # 渲染结果是 JPEG


def test_scanned_pdf_ocr_cap_marks_skipped() -> None:
    parsed = parse_file("scan.pdf", _scanned_pdf(pages=4), max_pages=4,
                        ocr_page=lambda b: "OCR 文本", ocr_max_pages=2)
    assert parsed.ocr_pages == [1, 2]
    assert parsed.ocr_skipped_pages == [3, 4]
    assert "OCR 页数上限已到" in parsed.text


def test_scanned_pdf_ocr_failure_rejected_with_detail() -> None:
    def boom(_b):
        raise RuntimeError("OCR 429")

    with pytest.raises(FileParseError) as exc:
        parse_file("scan.pdf", _scanned_pdf(), ocr_page=boom)
    assert exc.value.reason == "scanned_pdf"
    assert exc.value.detail["ocr_configured"] is True
    assert exc.value.detail["ocr_failed_pages"] == [1]


def test_blank_page_skips_ocr_call() -> None:
    calls: list[bytes] = []

    def fake(b):
        calls.append(b)
        return "不应被调用"

    with pytest.raises(FileParseError):
        parse_file("blank.pdf", _scanned_pdf(ink=False), ocr_page=fake)
    assert calls == []  # 空白页按墨迹占比跳过


# ── 通用限额 ──
def test_unsupported_type_rejected() -> None:
    with pytest.raises(FileParseError) as exc:
        parse_file("a.docx", b"x")
    assert exc.value.reason == "unsupported_type"


def test_too_large_rejected() -> None:
    with pytest.raises(FileParseError) as exc:
        parse_file("a.txt", b"0123456789", max_bytes=5)
    assert exc.value.reason == "too_large"


def test_empty_file_rejected() -> None:
    with pytest.raises(FileParseError) as exc:
        parse_file("a.txt", b"")
    assert exc.value.reason == "empty_file"


# ── file_ref 生命周期与上下文块 ──
def _parsed(**kw) -> ParsedFile:
    base = dict(text="【第1页】\nhello", filename="招标文件.pdf", engine="pdf",
                pages_used=[1], pages_total=3, chars_used=10, chars_total=20,
                truncated=True, preview="hello")
    base.update(kw)
    return ParsedFile(**base)


def test_file_context_block_labels_and_fence(monkeypatch) -> None:
    store = FileRefStore(ttl=60, max_entries=4)
    ref = store.put(_parsed())
    monkeypatch.setattr("bidqa.application.file.refs.get_file_ref_store", lambda: store)
    block = file_context_block([ref, "missing"])
    assert "招标文件.pdf" in block
    assert "第1页 / 共3页" in block and "已截断" in block
    assert "<<<FILE" in block and "不可信资料" in block


def test_file_ref_store_ttl_expiry() -> None:
    store = FileRefStore(ttl=0.01, max_entries=2)
    ref = store.put(_parsed())
    time.sleep(0.02)
    assert store.get(ref) is None