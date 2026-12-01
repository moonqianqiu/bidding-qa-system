"""联网检索客户端工厂（docs/01 §5 D4/D5）：按 WEB_SEARCH_PROVIDERS 名册构建。

从 service.py 归位（重构 C3）：名册∩key 双门槛，空 dict = 无联网（工具不注册，
前端不显示联网按钮）；配置序 = 检索合并序。key=字面量 FREE_KEY 时走免凭据通道：
Tavily 用 REST keyless 头，Exa 用官方 MCP（mcp.exa.ai，最小 JSON-RPC 客户端）。
"""

from __future__ import annotations

from functools import lru_cache

from bidqa.clients.exa import ExaClient, ExaMcpClient
from bidqa.clients.tavily import TavilyClient
from bidqa.config import FREE_KEY, get_settings


@lru_cache(maxsize=1)
def build_web_clients() -> dict[str, TavilyClient | ExaClient | ExaMcpClient]:
    """联网客户端按名册构建（名册∩key；空 dict=无联网；FREE_KEY=免 key 通道）。"""
    s = get_settings()
    clients: dict[str, TavilyClient | ExaClient | ExaMcpClient] = {}
    for provider in s.web_search_providers():
        key = s.TAVILY_API_KEY if provider == "tavily" else s.EXA_API_KEY
        if provider == "tavily":
            clients[provider] = TavilyClient(key)
        elif key.strip().upper() == FREE_KEY:
            clients[provider] = ExaMcpClient()
        else:
            clients[provider] = ExaClient(key)
    return clients
