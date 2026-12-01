"""Exa 联网搜索客户端（docs/02 D5）：真实 key 走 REST；FREE_KEY 走官方 MCP（免 key）。

偏差说明（2026-11-08 实施定盘）：原 D5 spec 写「Exa 经官方 MCP SDK」，实施改 REST API
直调——免 MCP 重依赖。2026-12-01 追加免 key 通道：官方托管 MCP `mcp.exa.ai/mcp` 只支持
MCP 协议（Streamable HTTP + SSE），故实现最小 JSON-RPC 客户端（仍不引入 mcp SDK）。
两通道输出统一为 [{title,url,content}]，共用 WebCache（缓存键只按 provider 槽区分）。
"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

from bidqa.clients.siliconflow import DataSourceError, _post_with_retry

EXA_URL = "https://api.exa.ai/search"
EXA_MCP_URL = "https://mcp.exa.ai/mcp"

# depth 语义映射：D4 的 basic ↔ Exa 的 auto（keyword/neural/auto 三档取折中）
_DEPTH_TO_EXA = {"basic": "auto", "advanced": "neural"}

_MCP_HEADERS = {"Content-Type": "application/json",
                "Accept": "application/json, text/event-stream"}
_MCP_INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                        "clientInfo": {"name": "bidqa", "version": "0.1"}}}
_ENTRY_SEP = re.compile(r"\n+(?=Title:)")


class ExaClient:
    """Exa REST（真实 key）：鉴权走 x-api-key 头。"""

    def __init__(self, api_key: str, timeout: float = 30.0):
        self.api_key = api_key
        self._client = httpx.Client(timeout=timeout, trust_env=False,
                                    headers={"x-api-key": api_key})

    def search(self, query: str, depth: str = "basic", max_results: int = 5) -> list[dict]:
        data = _post_with_retry(
            self._client, EXA_URL,
            {"query": query, "numResults": max_results,
             "type": _DEPTH_TO_EXA.get(depth, "auto"), "contents": {"text": True}},
            source="web_search",
        )
        return [
            {"title": r.get("title", ""), "url": r.get("url", ""),
             "content": (r.get("text") or "")[:500]}
            for r in data.get("results", [])
        ]

    def ping(self) -> bool:
        return bool(self.api_key)

    def close(self) -> None:
        self._client.close()


class ExaMcpClient:
    """Exa 免 key 通道：官方托管 MCP（keyless 只开放 web_search_exa / web_fetch_exa）。

    每次 search 新建会话：initialize → tools/call（Exa 不强制 initialized 通知，少一次
    往返）；结果是一段分段纯文本（Title:/URL:/Published:/Author:/Highlights:），
    解析成 [{title,url,content}]。免 key 有独立限流（429 原样上抛，不重试）；
    官方说明 IPv6/代理路径可能 403。depth 仅 REST 通道生效，MCP 只透传 numResults。
    """

    def __init__(self, timeout: float = 30.0):
        self._client = httpx.Client(timeout=timeout, trust_env=False)

    def search(self, query: str, depth: str = "basic", max_results: int = 5) -> list[dict]:
        sid = self._initialize()
        headers = dict(_MCP_HEADERS)
        if sid:
            headers["Mcp-Session-Id"] = sid
        headers["MCP-Protocol-Version"] = "2025-03-26"
        resp = self._client.post(EXA_MCP_URL, headers=headers, json={
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "web_search_exa",
                       "arguments": {"query": query, "numResults": max_results}},
        })
        result = _mcp_object(resp, 2).get("result") or {}
        if result.get("isError"):
            raise DataSourceError("web_search", f"Exa MCP error: {str(result)[:200]}")
        return _entries_from_content(result.get("content") or [])

    def _initialize(self) -> str:
        resp = self._client.post(EXA_MCP_URL, headers=_MCP_HEADERS, json=_MCP_INIT)
        _mcp_object(resp, 1)  # 校验 JSON-RPC 无 error；会话 id 在响应头
        return resp.headers.get("mcp-session-id", "")

    def ping(self) -> bool:
        return True  # 免 key 端点公开可用

    def close(self) -> None:
        self._client.close()


def _mcp_object(resp: httpx.Response, rid: int) -> dict[str, Any]:
    """从 JSON 或 SSE 响应里取指定 id 的 JSON-RPC 消息；HTTP/JSON-RPC 错误统一上抛。"""
    if resp.status_code != 200:
        raise DataSourceError("web_search",
                              f"Exa MCP HTTP {resp.status_code}: {resp.text[:200]}")
    objs: list[dict[str, Any]] = []
    if resp.headers.get("content-type", "").startswith("text/event-stream"):
        for line in resp.text.splitlines():
            if not line.startswith("data: "):
                continue
            try:
                obj = json.loads(line[6:])
            except ValueError:
                continue
            if isinstance(obj, dict):
                objs.append(obj)
    else:
        try:
            obj = resp.json()
        except ValueError:
            raise DataSourceError("web_search", "Exa MCP 响应非 JSON") from None
        if isinstance(obj, dict):
            objs.append(obj)
    match = next((o for o in objs if o.get("id") == rid), None) or (objs[-1] if objs else None)
    if match is None:
        raise DataSourceError("web_search", "Exa MCP 响应缺少 JSON-RPC 消息")
    if "error" in match:
        raise DataSourceError("web_search", f"Exa MCP JSON-RPC error: {match['error']}")
    return match


def _entries_from_content(content: list[Any]) -> list[dict]:
    texts = [str(c.get("text") or "") for c in content
             if isinstance(c, dict) and c.get("type") == "text"]
    return _parse_entries("\n".join(texts))


def _parse_entries(raw: str) -> list[dict]:
    """MCP 文本结果 → [{title,url,content}]；上游若改 JSON 结构走兜底解析。"""
    text = raw.strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if isinstance(data, dict):
        data = data.get("results")
    if isinstance(data, list):
        return [e for e in (_norm_entry(x) for x in data) if e]
    entries: list[dict] = []
    for block in _ENTRY_SEP.split(text):
        entry = _parse_text_block(block.strip())
        if entry:
            entries.append(entry)
    return entries


def _parse_text_block(block: str) -> dict | None:
    lines = block.splitlines()
    if len(lines) < 2 or not lines[0].startswith("Title:"):
        return None
    url = lines[1][4:].strip() if lines[1].startswith("URL:") else ""
    if not url:
        return None
    rest = lines[2:]
    if "Highlights:" in rest:
        body = "\n".join(rest[rest.index("Highlights:") + 1:]).strip()
    else:
        body = "\n".join(ln for ln in rest
                         if not ln.startswith(("Published:", "Author:"))).strip()
    return {"title": lines[0][6:].strip(), "url": url, "content": body[:500]}


def _norm_entry(item: Any) -> dict | None:
    if not isinstance(item, dict):
        return None
    url = str(item.get("url") or "").strip()
    if not url:
        return None
    content = item.get("text") or item.get("content") or item.get("snippet") or ""
    return {"title": str(item.get("title") or ""), "url": url,
            "content": str(content)[:500]}