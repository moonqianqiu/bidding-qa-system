"""聊天附件解析（Phase 1+2）：PDF/TXT/MD 分块、页范围、扫描件 OCR、硬上限、按问题选段。"""

from __future__ import annotations

import io
import time

import pytest
from PIL import Image, ImageDraw

from bidqa.application.file.parse import FileParseError, ParsedFile, parse_file
from bidqa.application.file.refs import FileRefStore, file_context_block
from bidqa.application.file.select import select_blocks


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
    assert parsed.engine == "txt" and parsed.unit == "block"
    assert parsed.blocks == [(1, "招标文件正文")]
    assert parsed.pages_total == 1 and parsed.chars_total == len("招标文件正文")


def test_txt_gb18030_fallback() -> None:
    parsed = parse_file("a.txt", "招标投标法".encode("gb18030"))
    assert parsed.blocks[0][1] == "招标投标法"  # UTF-8 失败后按 GB18030 兜底


def test_txt_splits_on_blank_lines() -> None:
    parsed = parse_file("a.txt", "段落一\n\n段落二\n\n段落三".encode())
    assert [b for _, b in parsed.blocks] == ["段落一", "段落二", "段落三"]
    assert parsed.pages_total == 3


def test_txt_long_paragraph_split() -> None:
    parsed = parse_file("a.txt", ("甲" * 5000).encode())
    assert len(parsed.blocks) > 1  # 超 _BLOCK_MAX_CHARS 再切
    assert parsed.chars_total == 5000


def test_md_supported() -> None:
    assert parse_file("a.md", b"# title\nbody").engine == "md"


# ── PDF：分块 / 页范围 / 硬上限 ──
def test_pdf_blocks_and_markers() -> None:
    parsed = parse_file("a.pdf", _build_pdf(["Alpha", "Beta"]))
    assert parsed.engine == "pdf" and parsed.unit == "page"
    assert parsed.pages_total == 2 and [n for n, _ in parsed.blocks] == [1, 2]
    assert "Alpha" in parsed.blocks[0][1] and "Beta" in parsed.blocks[1][1]


def test_pdf_not_truncated_at_parse() -> None:
    # 解析期不再按预算截断：所有页全存
    parsed = parse_file("a.pdf", _build_pdf(["A" * 400] * 5))
    assert len(parsed.blocks) == 5
    assert parsed.chars_total > 1500


def test_pdf_page_range_selects_pages() -> None:
    parsed = parse_file("a.pdf", _build_pdf(["Alpha", "Beta", "Gamma"]), page_range="2")
    assert [n for n, _ in parsed.blocks] == [2]
    assert "Beta" in parsed.blocks[0][1] and "Alpha" not in parsed.blocks[0][1]
    assert parsed.pages_total == 3  # 总页数如实上报


def test_pdf_over_parse_cap_requires_range_or_ingest() -> None:
    with pytest.raises(FileParseError) as exc:
        parse_file("a.pdf", _build_pdf(["A", "B", "C"]), max_parse_pages=2)
    assert exc.value.reason == "too_many_pages"
    assert exc.value.detail["pages_total"] == 3 and exc.value.detail["max_pages"] == 2


def test_pdf_range_exceeding_cap_rejected() -> None:
    with pytest.raises(FileParseError) as exc:
        parse_file("a.pdf", _build_pdf(["A", "B", "C"]), page_range="1-3",
                   max_parse_pages=2)
    assert exc.value.reason == "too_many_pages"


def test_pdf_invalid_range_rejected() -> None:
    with pytest.raises(FileParseError) as exc:
        parse_file("a.pdf", _build_pdf(["A", "B"]), page_range="9-10")
    assert exc.value.reason == "invalid_page_range"


def test_pdf_store_cap_truncates_tail() -> None:
    parsed = parse_file("a.pdf", _build_pdf(["A" * 400] * 5), store_max_chars=500)
    assert parsed.store_truncated is True
    assert len(parsed.blocks) < 5


# ── 扫描件 OCR ──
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
    assert parsed.ocr_pages == [1]
    assert "OCR 识别文本" in parsed.blocks[0][1]
    assert calls and calls[0].startswith(b"\xff\xd8")  # 渲染结果是 JPEG


def test_scanned_pdf_ocr_cap_marks_skipped() -> None:
    parsed = parse_file("scan.pdf", _scanned_pdf(pages=4),
                        ocr_page=lambda b: "OCR 文本", ocr_max_pages=2)
    assert parsed.ocr_pages == [1, 2]
    assert parsed.ocr_skipped_pages == [3, 4]
    assert parsed.blocks[2][1] == "" and parsed.blocks[3][1] == ""  # 跳过页留空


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


# ── 按问题选段（select_blocks）──
def test_select_all_when_within_budget() -> None:
    blocks = [(1, "短内容"), (2, "另一段")]
    chosen, truncated, labels = select_blocks(blocks, "任意问题", budget=10_000)
    assert chosen == blocks and truncated is False and labels == [1, 2]


def test_select_picks_relevant_block_by_question() -> None:
    blocks = [
        (1, "本项目无关的施工安全说明" * 20),
        (2, "本项目预算金额为300万元，最高限价300万元" * 20),
        (3, "其他人员配置要求" * 20),
    ]
    chosen, truncated, labels = select_blocks(blocks, "预算金额是多少", budget=200)
    assert truncated is True and 2 in labels
    assert any("预算" in body for _, body in chosen)


def test_select_zero_budget_empty() -> None:
    chosen, truncated, labels = select_blocks([(1, "x")], "q", budget=0)
    assert chosen == [] and truncated is True and labels == []


# ── file_ref 生命周期与上下文块 ──
def _parsed(**kw) -> ParsedFile:
    base = dict(filename="招标文件.pdf", engine="pdf", unit="page",
                blocks=[(1, "hello"), (2, "world")], pages_total=2,
                chars_total=11, store_truncated=False, preview="hello")
    base.update(kw)
    return ParsedFile(**base)


def test_file_context_block_fits_whole(monkeypatch) -> None:
    store = FileRefStore(ttl=60, max_entries=4)
    ref = store.put(_parsed())
    monkeypatch.setattr("bidqa.application.file.refs.get_file_ref_store", lambda: store)
    block = file_context_block([ref, "missing"], question="hello")
    assert "招标文件.pdf" in block and "共2页" in block
    assert "【第1页】" in block and "hello" in block and "【第2页】" in block
    assert "已按问题选取" not in block  # 全文装得下 → 不选段
    assert "<<<FILE" in block and "不可信资料" in block


def test_file_context_block_selects_when_over_budget(monkeypatch) -> None:
    store = FileRefStore(ttl=60, max_entries=4)
    big = _parsed(blocks=[(1, "无关" * 50), (2, "预算金额最高限价" * 50), (3, "其他" * 50)],
                  pages_total=3, chars_total=600)
    ref = store.put(big)
    monkeypatch.setattr("bidqa.application.file.refs.get_file_ref_store", lambda: store)
    block = file_context_block([ref], question="预算金额", budget=120)
    assert "已按问题选取页" in block and "2" in block
    assert "预算" in block


def test_file_ref_store_ttl_expiry() -> None:
    store = FileRefStore(ttl=0.01, max_entries=2)
    ref = store.put(_parsed())
    time.sleep(0.02)
    assert store.get(ref) is None
