"""三槽位通用 OpenAI-compatible LLM 适配器（docs/01 clients 层；C8）。

无预置厂商枚举：{base_url, api_key, model} 即插即用。四方法接口：
chat / chat_stream / chat_stream_round / chat_raw（评测用原样透传）。
流式解析 SSE data: 行；上游若自带 reasoning 字段则直接丢弃（不做思考展示）。
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from typing import Any

import httpx

from bidqa.clients.siliconflow import DataSourceError, _post_with_retry

logger = logging.getLogger("bidqa.clients.llm")


def _first_choice(data: dict, *, required: bool = True) -> dict | None:
    """取 choices[0] 的唯一入口：非流式缺字段/空数组按数据源降级（5031）；
    流式允许 usage-only 等无 choices 的块（required=False → 跳过），不误判成故障。"""
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        if required:
            raise DataSourceError("chat", "上游响应缺少 choices[0]")
        return None
    return choices[0]


class ChatClient:
    def __init__(self, base_url: str, api_key: str, model: str, timeout: float = 120.0,
                 max_tokens: int | None = None,
                 extra_body: dict[str, Any] | None = None):
        self.model = model
        self._max_tokens = max_tokens
        # 通用 OpenAI-compatible 附加字段（模型族开关，如关闭思考）；chat_raw 原样透传不受影响
        self.extra_body = dict(extra_body or {})
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
            trust_env=False,
        )

    def _budgeted(self, payload: dict) -> dict:
        """注入主槽位输出预算（CHAT_MAX_TOKENS）：思考型上游先烧 reasoning 再出正文，
        预算不足时正文为空（2026-11-11 trace 9a86dbb765a9：图表正常、正文空）；
        None = 不传，维持上游默认。chat_raw 评测透传不受影响。"""
        merged = {**self.extra_body, **payload}
        if self._max_tokens:
            merged["max_tokens"] = self._max_tokens
        return merged

    # ── 非流式 ──
    def chat(self, messages: list[dict], temperature: float = 0.3) -> str:
        data = _post_with_retry(
            self._client, "/chat/completions",
            self._budgeted({"model": self.model, "messages": messages,
                            "temperature": temperature}),
            source="chat",
        )
        choice = _first_choice(data)
        assert choice is not None  # required=True 时不会返回 None；帮类型检查窄化
        return choice.get("message", {}).get("content") or ""

    def chat_raw(self, payload: dict) -> dict:
        """评测/调试用：原样透传 payload，返回完整响应 JSON。"""
        return _post_with_retry(self._client, "/chat/completions", payload, source="chat")

    def chat_tools(self, messages: list[dict], tools: list[dict],
                   temperature: float = 0.3) -> dict:
        """function-calling 轮次调用（C3 工具循环专用）：返回 assistant message dict
        （{role, content, tool_calls?}，tool_calls[].function.arguments 为 JSON 字符串）。"""
        data = _post_with_retry(
            self._client, "/chat/completions",
            self._budgeted({"model": self.model, "messages": messages, "tools": tools,
                            "temperature": temperature}),
            source="chat",
        )
        choice = _first_choice(data)
        assert choice is not None  # required=True 时不会返回 None；帮类型检查窄化
        return choice.get("message") or {}

    def chat_stream_round(self, messages: list[dict], tools: list[dict],
                          temperature: float = 0.3) -> Iterator[tuple[str, Any]]:
        """流式 function-calling 轮次（C6 真流式核心）：
        yield ("content", 文本增量) —— 最终回答的打字机来源；
        yield ("tool", (index, id, name, arguments片段)) —— 由调用方拼装 tool_calls。
        流结束后由调用方判断走工具轮还是收口。"""
        payload = {"model": self.model, "messages": messages, "tools": tools,
                   "temperature": temperature}
        for data in self._stream_chunks(payload):
            choice = _first_choice(data, required=False)
            if choice is None:
                continue
            delta = choice.get("delta", {})
            if delta.get("content"):
                yield ("content", delta["content"])
            for tc in delta.get("tool_calls") or []:
                fn = tc.get("function", {})
                yield ("tool", (tc.get("index", 0), tc.get("id"),
                                fn.get("name"), fn.get("arguments")))

    # ── 流式 ──
    def _stream_chunks(self, payload: dict) -> Iterator[dict]:
        """流式请求单一入口：非 200 立即抛 DataSourceError（5031 降级）；
        200 但零 data 块记 warning 后按空流返回，由上层兜底（不做端点特判重试）。"""
        payload = self._budgeted({**payload, "stream": True})
        with self._client.stream("POST", "/chat/completions", json=payload) as resp:
            if resp.status_code != 200:
                body = resp.read().decode("utf-8", "replace")
                raise DataSourceError("chat", f"HTTP {resp.status_code}: {body[:200]}")
            chunks = 0
            for line in resp.iter_lines():
                if not line.startswith("data:"):
                    continue
                chunk = line[5:].strip()
                if chunk == "[DONE]":
                    break
                chunks += 1
                yield json.loads(chunk)
            if chunks == 0:
                logger.warning("上游流式响应为空 model=%s", self.model)

    def chat_stream(self, messages: list[dict], temperature: float = 0.3) -> Iterator[str]:
        """正文增量（跳过 reasoning_content）。"""
        for chunk in self._stream_chunks({"model": self.model, "messages": messages,
                                         "temperature": temperature}):
            choice = _first_choice(chunk, required=False)
            if choice is None:
                continue
            delta = choice.get("delta", {})
            content = delta.get("content")
            if content:
                yield content

    def ping(self) -> bool:
        try:
            resp = self._client.get("/models")
            return resp.status_code == 200
        except httpx.HTTPError:
            return False

    def close(self) -> None:
        self._client.close()
