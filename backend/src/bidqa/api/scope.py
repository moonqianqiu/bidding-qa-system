"""请求可见域判据（docs/01 §3.1 会话隔离）：API 层唯一入口。

此前 `_scope` 定义在 `api/conversations.py`，`api/chat/stream.py` 反向私有导入；
移到独立模块后读侧（列表/详情）与写侧（SSE 落库）共用同一判据，且不再跨端点
私有依赖。返回值 `(viewer_user_id, machine_domain)`；None=legacy 不过滤。
"""

from __future__ import annotations

from fastapi import Request

from bidqa.auth.identity import ROLE_ADMIN


def scope(request: Request) -> tuple[str | None, bool]:
    """identity → (viewer_user_id, machine_domain)；None（legacy）=不过滤（旧行为）。"""
    identity = getattr(request.state, "identity", None)
    if identity is None:
        return None, False
    if identity.user_id is None:
        return None, True  # 机器域（机器主 token；游客已被中间件拦）
    return identity.user_id, identity.role == ROLE_ADMIN
