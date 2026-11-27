"""GET /api/dashboard（A16）：业务数据看板聚合。

与 /api/system/* 的区别：**这是业务数据视图，不属管理面**——任何已登录用户可读
（中间件只要求 Bearer 会话），故路径刻意避开 `/api/system` 前缀的 admin 门禁。

30s 缓存与 health/console 同款语义（后端缓存，非前端）。
`traffic` 节是**进程内**请求统计（后端重启归零），不是「今日」——字段名与
注记如实写，避免把累计数当日报。
"""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter

from bidqa.application.admin import dashboard as dashboard_app
from bidqa.obs.logs import request_stats

router = APIRouter()

_cache: tuple[float, dict[str, Any]] | None = None
_TTL = 30.0

CHAT_PATH = "/api/chat/stream"


def _traffic() -> dict[str, Any]:
    """进程内请求统计（H2 request_stats）：发送次数=对话流端点累计调用数。"""
    chat = request_stats.get(CHAT_PATH) or {"count": 0, "errors": 0}
    return {
        "sends": int(chat.get("count", 0)),
        "send_errors": int(chat.get("errors", 0)),
        "note": "本次进程启动以来的累计值（后端重启归零）",
    }


@router.get("/api/dashboard")
def business_dashboard() -> dict[str, Any]:
    """业务看板：kpi + daily + top{region,subject,purchaser,supplier} + feedback + traffic。

    PG 不可用 → 数据面整节 `{"status": "不可用"}`（诚实降级，不记 0），traffic 照常。"""
    global _cache
    now = time.monotonic()
    if _cache and now - _cache[0] < _TTL:
        return _cache[1]
    data = dashboard_app.collect()
    data["traffic"] = _traffic()
    data["cache"] = f"{int(_TTL)}s"
    _cache = (now, data)
    return data
