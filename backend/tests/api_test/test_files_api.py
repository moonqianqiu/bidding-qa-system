"""POST /api/files/parse 契约测试：成功/体积/类型/页范围/游客门禁外的参数口径。"""

from __future__ import annotations

import base64
import time

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from bidqa.api.chat.schema import ChatStreamRequest
from bidqa.api.ratelimit import get_limiter
from bidqa.main import create_app


@pytest.fixture(autouse=True)
def _reset_rate_limiter():
    """共享限流桶按进程存在：本文件用完必须清零，避免污染 chat 端点测试。"""
    get_limiter().reset()
    yield
    get_limiter().reset()


def _client(settings_factory, **extra) -> TestClient:
    return TestClient(create_app(settings_factory(**extra)))


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _build_pdf(pages: list[str]) -> bytes:
    n = len(pages)
    font_id = 3 + 2 * n
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(n))
    objs: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode(),
    ]
    for i, text in enumerate(pages):
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Contents {4 + 2 * i} 0 R /Resources << /Font << /F1 {font_id} 0 R >> >> >>"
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


def test_parse_txt_success(settings_factory) -> None:
    client = _client(settings_factory, USERS_ENABLED="false")
    r = client.post("/api/files/parse", json={
        "filename": "法规.txt", "content_base64": _b64("招标文件正文".encode())})
    assert r.status_code == 200
    body = r.json()
    assert body["file_ref"].startswith("file_")
    assert body["engine"] == "txt" and body["unit"] == "block"
    assert body["pages_total"] == 1 and body["select_by_query"] is False
    assert body["preview"].startswith("招标文件正文")
    assert "text" not in body and "blocks" not in body  # 全文只存 RefStore


def test_parse_oversize_413(settings_factory) -> None:
    client = _client(settings_factory, USERS_ENABLED="false", CHAT_FILE_MAX_MB="1")
    r = client.post("/api/files/parse", json={
        "filename": "big.txt", "content_base64": _b64(b"0" * (1024 * 1024 + 1))})
    assert r.status_code == 413 and r.json()["error_code"] == 4131


def test_parse_unsupported_type_400(settings_factory) -> None:
    client = _client(settings_factory, USERS_ENABLED="false")
    r = client.post("/api/files/parse", json={
        "filename": "a.docx", "content_base64": _b64(b"x")})
    assert r.status_code == 400
    assert r.json()["detail"]["reason"] == "unsupported_type"


def test_parse_invalid_base64_400(settings_factory) -> None:
    client = _client(settings_factory, USERS_ENABLED="false")
    r = client.post("/api/files/parse", json={
        "filename": "a.txt", "content_base64": "not-base64!!"})
    assert r.status_code == 400
    assert r.json()["detail"]["reason"] == "invalid_base64"


def test_parse_too_many_pages_and_page_range_rescue(settings_factory) -> None:
    client = _client(settings_factory, USERS_ENABLED="false", CHAT_FILE_PARSE_MAX_PAGES="1")
    pdf = _b64(_build_pdf(["Alpha", "Beta"]))
    blocked = client.post("/api/files/parse", json={
        "filename": "a.pdf", "content_base64": pdf})
    assert blocked.status_code == 400
    detail = blocked.json()["detail"]
    assert detail["reason"] == "too_many_pages"
    assert detail["pages_total"] == 2 and detail["max_pages"] == 1

    rescued = client.post("/api/files/parse", json={
        "filename": "a.pdf", "content_base64": pdf, "page_range": "2"})
    assert rescued.status_code == 200
    assert rescued.json()["unit"] == "page" and rescued.json()["pages_total"] == 2


def test_parse_select_by_query_flag(settings_factory) -> None:
    client = _client(settings_factory, USERS_ENABLED="false", CHAT_FILE_MAX_CHARS="10")
    r = client.post("/api/files/parse", json={
        "filename": "a.txt", "content_base64": _b64(("甲" * 100).encode())})
    assert r.status_code == 200
    assert r.json()["select_by_query"] is True  # 超预算 → 发送时按问题选段


def test_chat_schema_file_refs_max_three() -> None:
    assert ChatStreamRequest(message="x", file_refs=["a", "b", "c"]).file_refs == ["a", "b", "c"]
    with pytest.raises(ValidationError):
        ChatStreamRequest(message="x", file_refs=["a", "b", "c", "d"])


def test_chat_schema_combined_attachment_limit() -> None:
    ok = ChatStreamRequest(message="x", image_refs=["a", "b"], file_refs=["c"])
    assert ok.file_refs == ["c"]
    with pytest.raises(ValidationError):
        ChatStreamRequest(message="x", image_refs=["a", "b"], file_refs=["c", "d"])
    with pytest.raises(ValidationError):  # 图片本身也收口到 3
        ChatStreamRequest(message="x", image_refs=["a", "b", "c", "d"])


def test_parse_timeout_503(settings_factory, monkeypatch) -> None:
    from bidqa.application.file import parse as parse_mod

    def slow(*args, **kwargs):
        time.sleep(2)
        return None

    monkeypatch.setattr(parse_mod, "parse_file", slow)
    client = _client(settings_factory, USERS_ENABLED="false",
                     CHAT_FILE_PARSE_TIMEOUT_SECONDS="1")
    r = client.post("/api/files/parse", json={
        "filename": "a.txt", "content_base64": _b64(b"hello")})
    assert r.status_code == 503 and r.json()["error_code"] == 5031
    assert r.json()["detail"]["reason"] == "timeout"


def test_health_exposes_chat_file_limits(settings_factory) -> None:
    client = _client(settings_factory, USERS_ENABLED="false")
    r = client.get("/api/health")
    assert r.status_code == 200
    limits = r.json()["chat_file"]
    assert limits["max_total"] == 3
    assert limits["max_chars"] == 15000  # 单文件注入预算
    assert limits["max_pages"] >= 1 and limits["ocr_max_pages"] >= 1