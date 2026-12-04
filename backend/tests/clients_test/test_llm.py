"""M1-7：通用 OpenAI-compatible LLM 适配器（respx 模拟四方法）。"""

import json as _json
import logging

import httpx
import pytest
import respx

from bidqa.clients.llm import ChatClient
from bidqa.clients.siliconflow import DataSourceError

BASE = "https://chat.example/v1"
MESSAGES = [{"role": "user", "content": "你好"}]


def sse_lines(*chunks: dict) -> httpx.Response:
    body = "".join(f"data: {_json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})


@respx.mock
def test_chat_non_stream():
    respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(200, json={
        "choices": [{"message": {"content": "答案"}}]}))
    client = ChatClient(BASE, "sk", "test-model")
    assert client.chat(MESSAGES) == "答案"
    body = respx.calls.last.request.read().decode()
    assert "test-model" in body and "你好" in body


@respx.mock
def test_chat_stream_parses_sse():
    respx.post(f"{BASE}/chat/completions").mock(return_value=sse_lines(
        {"choices": [{"delta": {"content": "你"}}]},
        {"choices": [{"delta": {"content": "好"}}]},
    ))
    client = ChatClient(BASE, "sk", "m")
    assert list(client.chat_stream(MESSAGES)) == ["你", "好"]


@respx.mock
def test_chat_raw_passthrough():
    respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(200, json={
        "id": "x", "choices": []}))
    client = ChatClient(BASE, "sk", "m")
    payload = {"model": "m", "messages": MESSAGES, "temperature": 0}
    assert client.chat_raw(payload)["id"] == "x"


@respx.mock
def test_missing_choices_degrades_not_keyerror():
    """P2-2：上游漏 choices/空数组 → 5031 降级，不允许 KeyError/IndexError 穿透成 500。"""
    respx.post(f"{BASE}/chat/completions").mock(side_effect=[
        httpx.Response(200, json={"id": "x"}),
        httpx.Response(200, json={"choices": []}),
    ])
    client = ChatClient(BASE, "sk", "m")
    with pytest.raises(DataSourceError, match="choices"):
        client.chat(MESSAGES)
    with pytest.raises(DataSourceError, match="choices"):
        client.chat_tools(MESSAGES, [])


@respx.mock
def test_stream_skips_usage_only_chunks():
    """P2-2：流式块无 choices（如纯 usage）跳过，不误判故障也不影响正文。"""
    respx.post(f"{BASE}/chat/completions").mock(return_value=sse_lines(
        {"choices": [{"delta": {"content": "好"}}]},
        {"usage": {"total_tokens": 3}},
    ))
    client = ChatClient(BASE, "sk", "m")
    assert list(client.chat_stream(MESSAGES)) == ["好"]


@respx.mock
def test_500_raises_source_error():
    respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(500, json={}))
    client = ChatClient(BASE, "sk", "m")
    with pytest.raises(DataSourceError):
        client.chat(MESSAGES)


# ── 上游 429：一律立即报错、不重试（2026-12-01 移除早期的 sensenova 定向重试）──
SENSENOVA = "https://token.sensenova.cn/v1"


@respx.mock
def test_429_stream_raises_without_retry():
    route = respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(429, json={}))
    client = ChatClient(BASE, "sk", "m")
    with pytest.raises(DataSourceError, match="429"):
        list(client.chat_stream(MESSAGES))
    assert route.call_count == 1


@respx.mock
def test_429_non_stream_raises_without_retry():
    route = respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(429, json={}))
    client = ChatClient(BASE, "sk", "m")
    with pytest.raises(DataSourceError, match="429"):
        client.chat(MESSAGES)
    assert route.call_count == 1


@respx.mock
def test_sensenova_host_429_also_raises_without_retry():
    """白名单已移除：即便端点 host 是 token.sensenova.cn 也不再重试（锁删除，防回归）。"""
    route = respx.post(f"{SENSENOVA}/chat/completions").mock(
        return_value=httpx.Response(429, json={}))
    client = ChatClient(SENSENOVA, "sk", "m")
    with pytest.raises(DataSourceError, match="429"):
        list(client.chat_stream(MESSAGES))
    assert route.call_count == 1


# ── 上游空流（200 但 0 个 data 块）：不补发，记 warning 后交上层兜底 ──


@respx.mock
def test_empty_stream_returns_without_retry(caplog):
    route = respx.post(f"{BASE}/chat/completions").mock(return_value=sse_lines())
    client = ChatClient(BASE, "sk", "m")
    with caplog.at_level(logging.WARNING, logger="bidqa.clients.llm"):
        assert list(client.chat_stream_round(MESSAGES, tools=[])) == []
    assert route.call_count == 1  # 不重试
    assert any("流式响应为空" in r.message for r in caplog.records)


# ── 主槽位输出预算（CHAT_MAX_TOKENS）：思考型上游先烧 reasoning 再出正文，──
# 预算不足时正文为空（2026-11-11 trace 9a86dbb765a9 现场复现）。

@respx.mock
def test_max_tokens_injected_all_paths():
    route = respx.post(f"{BASE}/chat/completions").mock(side_effect=[
        httpx.Response(200, json={"choices": [{"message": {"content": "答案"}}]}),
        httpx.Response(200, json={"choices": [{"message": {"content": "答案"}}]}),
        sse_lines({"choices": [{"delta": {"content": "好"}}]}),
    ])
    client = ChatClient(BASE, "sk", "m", max_tokens=8192)
    assert client.chat(MESSAGES) == "答案"
    assert _json.loads(route.calls[0].request.read().decode())["max_tokens"] == 8192
    tools_payload = [{"type": "function", "function": {"name": "t", "parameters": {}}}]
    client.chat_tools(MESSAGES, tools_payload)
    assert _json.loads(route.calls[1].request.read().decode())["max_tokens"] == 8192
    assert list(client.chat_stream(MESSAGES)) == ["好"]
    assert _json.loads(route.calls[2].request.read().decode())["max_tokens"] == 8192


@respx.mock
def test_max_tokens_none_omitted():
    respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(200, json={
        "choices": [{"message": {"content": "答案"}}]}))
    client = ChatClient(BASE, "sk", "m")  # 缺省：不传 max_tokens（上游默认）
    client.chat(MESSAGES)
    assert "max_tokens" not in _json.loads(respx.calls.last.request.read().decode())


@respx.mock
def test_max_tokens_not_injected_into_chat_raw():
    respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(200, json={
        "id": "x", "choices": []}))
    client = ChatClient(BASE, "sk", "m", max_tokens=8192)
    payload = {"model": "m", "messages": MESSAGES, "temperature": 0}
    client.chat_raw(payload)  # 评测/调试原样透传，预算不注入
    body = _json.loads(respx.calls.last.request.read().decode())
    assert "max_tokens" not in body


@respx.mock
def test_extra_body_merged_into_budgeted_but_not_raw():
    respx.post(f"{BASE}/chat/completions").mock(side_effect=[
        httpx.Response(200, json={"choices": [{"message": {"content": "答案"}}]}),
        httpx.Response(200, json={"id": "x", "choices": []}),
    ])
    client = ChatClient(BASE, "sk", "m",
                        extra_body={"chat_template_kwargs": {"enable_thinking": False}})
    client.chat(MESSAGES)
    body = _json.loads(respx.calls[0].request.read().decode())
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    client.chat_raw({"model": "m", "messages": MESSAGES})
    raw_body = _json.loads(respx.calls[1].request.read().decode())
    assert "chat_template_kwargs" not in raw_body  # 原样透传不被附加字段污染
