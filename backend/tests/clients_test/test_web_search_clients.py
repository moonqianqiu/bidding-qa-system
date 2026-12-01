"""联网检索客户端：Tavily/Exa 的免费 keyless 通道（FREE_KEY）+ 工厂路由。"""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from bidqa.clients.exa import EXA_MCP_URL, ExaClient, ExaMcpClient
from bidqa.clients.siliconflow import DataSourceError
from bidqa.clients.tavily import TAVILY_URL, TavilyClient
from bidqa.config import FREE_KEY


@respx.mock
def test_tavily_keyless_header_and_no_api_key() -> None:
    route = respx.post(TAVILY_URL).mock(return_value=httpx.Response(200, json={
        "results": [{"title": "t", "url": "https://a", "content": "c"}]}))
    out = TavilyClient(FREE_KEY).search("q")
    req = route.calls.last.request
    assert req.headers["x-tavily-access-mode"] == "keyless"
    assert "api_key" not in json.loads(req.read())  # 免 key 不带 body 字段
    assert out == [{"title": "t", "url": "https://a", "content": "c"}]


@respx.mock
def test_tavily_real_key_uses_body() -> None:
    route = respx.post(TAVILY_URL).mock(return_value=httpx.Response(200, json={"results": []}))
    TavilyClient("tvly-x").search("q")
    req = route.calls.last.request
    assert "x-tavily-access-mode" not in req.headers
    assert json.loads(req.read())["api_key"] == "tvly-x"  # key 优先生效


@respx.mock
def test_tavily_keyless_429_no_retry() -> None:
    route = respx.post(TAVILY_URL).mock(return_value=httpx.Response(429, text="limited"))
    with pytest.raises(DataSourceError):
        TavilyClient(FREE_KEY).search("q")
    assert route.call_count == 1  # 429 不重试（项目红线）


@respx.mock
def test_exa_mcp_keyless_parses_segmented_text() -> None:
    init = httpx.Response(
        200, headers={"Content-Type": "text/event-stream", "Mcp-Session-Id": "s1"},
        text='event: message\ndata: {"jsonrpc":"2.0","id":1,"result":'
             '{"protocolVersion":"2025-03-26"}}\n\n')
    payload = {"jsonrpc": "2.0", "id": 2, "result": {"content": [{"type": "text", "text":
        "Title: A\nURL: https://a\nPublished: 2026-01-01\nAuthor: N/A\nHighlights:\n内容A\n\n"
        "Title: B\nURL: https://b\nHighlights:\n内容B"}]}}
    call = httpx.Response(
        200, headers={"Content-Type": "text/event-stream"},
        text="event: message\ndata: " + json.dumps(payload, ensure_ascii=False) + "\n\n")
    route = respx.post(EXA_MCP_URL).mock(side_effect=[init, call])
    out = ExaMcpClient().search("q", max_results=2)
    assert [x["url"] for x in out] == ["https://a", "https://b"]
    assert out[0]["title"] == "A" and out[0]["content"].startswith("内容A")
    assert route.calls[1].request.headers["mcp-session-id"] == "s1"


@respx.mock
def test_exa_mcp_429_surfaces_without_retry() -> None:
    route = respx.post(EXA_MCP_URL).mock(return_value=httpx.Response(429, text="limited"))
    with pytest.raises(DataSourceError):
        ExaMcpClient().search("q")
    assert route.call_count == 1


@respx.mock
def test_exa_mcp_jsonrpc_error_surfaces() -> None:
    init = httpx.Response(
        200, headers={"Content-Type": "text/event-stream"},
        text='event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{}}\n\n')
    call = httpx.Response(
        200, headers={"Content-Type": "text/event-stream"},
        text='event: message\ndata: {"jsonrpc":"2.0","id":2,'
             '"error":{"code":-32602,"message":"bad"}}\n\n')
    respx.post(EXA_MCP_URL).mock(side_effect=[init, call])
    with pytest.raises(DataSourceError, match="-32602"):
        ExaMcpClient().search("q")


def test_exa_mcp_json_fallback() -> None:
    from bidqa.clients.exa import _parse_entries

    out = _parse_entries(json.dumps([{"title": "T", "url": "https://x", "text": "body"}]))
    assert out == [{"title": "T", "url": "https://x", "content": "body"}]


def test_web_factory_free_key_routes(monkeypatch) -> None:
    import bidqa.clients.web_factory as wf

    class FakeSettings:
        TAVILY_API_KEY = FREE_KEY
        EXA_API_KEY = FREE_KEY

        def web_search_providers(self) -> list[str]:
            return ["tavily", "exa"]

    monkeypatch.setattr(wf, "get_settings", lambda: FakeSettings())
    wf.build_web_clients.cache_clear()
    try:
        clients = wf.build_web_clients()
        assert isinstance(clients["tavily"], TavilyClient)
        assert isinstance(clients["exa"], ExaMcpClient)  # FREE_KEY → MCP，而非 REST
    finally:
        wf.build_web_clients.cache_clear()


def test_web_factory_real_key_routes_rest(monkeypatch) -> None:
    import bidqa.clients.web_factory as wf

    class FakeSettings:
        TAVILY_API_KEY = "tvly-x"
        EXA_API_KEY = "exa-x"

        def web_search_providers(self) -> list[str]:
            return ["tavily", "exa"]

    monkeypatch.setattr(wf, "get_settings", lambda: FakeSettings())
    wf.build_web_clients.cache_clear()
    try:
        clients = wf.build_web_clients()
        assert isinstance(clients["exa"], ExaClient)
    finally:
        wf.build_web_clients.cache_clear()