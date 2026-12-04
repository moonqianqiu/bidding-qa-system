"""用户体系端点（docs/01 §3.1）：登录 / 游客进入 / 当前身份 / 登出。

login/guest/me 在中间件豁免清单（登录引导，未登录可访问）；logout 需有效会话
（注销自身）。me 未登录返回 200 + authenticated:false（登录页渲染依据，
不产生 401 噪音）。store 不可用（PG 不可用）→ 503/5031（能力降级如实）。
"""

from __future__ import annotations

import secrets
import threading
import time
from collections import deque
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from bidqa.auth.factory import build_users_store
from bidqa.auth.identity import MACHINE_USERNAME, ROLE_ADMIN, Identity
from bidqa.config import get_settings
from bidqa.api.deps import degraded_503, rate_limited_429
from bidqa.errors import EC_FORBIDDEN, EC_UNAUTHORIZED, error_body

router = APIRouter()

# 登录失败限流（安全债 #11，2026-11-27）：此前登录**没有任何失败约束**，
# 口令可被无限次试。按 username 计失败次数（不看 IP：本项目单机/内网，
# 口径与「防口令爆破」目标一致；成功登录立即清零，正常用户误输几次不受影响）。
LOGIN_MAX_FAILS = 5
LOGIN_FAIL_WINDOW_S = 900.0  # 15 分钟
LOGIN_FAIL_MAX_USERS = 4096  # 失败表容量上限：随机用户名喷洒不能把进程内存撑爆

_login_fails: dict[str, deque[float]] = {}
_login_lock = threading.Lock()


def _fail_window(username: str, *, create: bool = False) -> deque[float] | None:
    """取该用户的有效失败时间戳（顺手淘汰窗口外条目，免长跑膨胀）。

    读路径（create=False）不建条目：否则任意随机 username 都能让表无界增长；
    写路径创建后按 LOGIN_FAIL_MAX_USERS 淘汰最早插入的键（只防内存，不追求精确）。"""
    now = time.monotonic()
    dq = _login_fails.get(username)
    if dq is None:
        if not create:
            return None
        while len(_login_fails) >= LOGIN_FAIL_MAX_USERS:
            _login_fails.pop(next(iter(_login_fails)), None)
        dq = deque()
        _login_fails[username] = dq
    while dq and now - dq[0] > LOGIN_FAIL_WINDOW_S:
        dq.popleft()
    if not dq and not create and username in _login_fails:
        _login_fails.pop(username, None)  # 窗口全过期：读时顺手回收空条目
    return dq


def _too_many_fails(username: str) -> int:
    """超限返回建议重试秒数（0 = 未超限）。"""
    with _login_lock:
        dq = _fail_window(username)
        if dq is None or len(dq) < LOGIN_MAX_FAILS:
            return 0
        return max(1, int(LOGIN_FAIL_WINDOW_S - (time.monotonic() - dq[0])))


def _record_fail(username: str) -> None:
    with _login_lock:
        dq = _fail_window(username, create=True)
        assert dq is not None
        dq.append(time.monotonic())


def _clear_fails(username: str) -> None:
    with _login_lock:
        _login_fails.pop(username, None)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


def _store_or_503() -> Any:
    store = build_users_store()
    if store is None:
        return None
    return store


def _503() -> JSONResponse:
    return degraded_503("postgres: 用户体系不可用")


@router.post("/api/auth/login")
def login(payload: LoginRequest, settings: Any = Depends(get_settings)) -> Any:
    """账号密码登录 → 发会话令牌；凭据错误统一 401/4011（不区分用户不存在，防枚举）。

    失败限流（429/4291）：同 username 15 分钟内失败 ≥5 次即拒绝，成功登录清零。"""
    store = _store_or_503()
    if store is None:
        return _503()
    username = payload.username.strip()
    retry_after = _too_many_fails(username)
    if retry_after:
        return rate_limited_429(retry_after)  # 先挡爆破再谈校验（校验要打库）
    session = store.login(username, payload.password,
                          settings.SESSION_TTL_HOURS)
    if session is None:
        _record_fail(username)
        return JSONResponse(status_code=401,
                            content=error_body(EC_UNAUTHORIZED, "用户名或密码错误"))
    _clear_fails(username)
    return session


@router.post("/api/auth/guest")
def guest(settings: Any = Depends(get_settings)) -> Any:
    """游客进入（app_settings.guest_enabled 运行时开关；关闭=403/4031）。"""
    store = _store_or_503()
    if store is None:
        return _503()
    session = store.login_guest(settings.SESSION_TTL_HOURS)
    if session is None:
        return JSONResponse(status_code=403,
                            content=error_body(EC_FORBIDDEN, "游客模式已关闭"))
    return session


@router.get("/api/auth/me")
def me(request: Request, settings: Any = Depends(get_settings)) -> dict[str, Any]:
    """当前身份（豁免端点，中间件未解析身份——此处自查）。登录页据此决定渲染/跳转。"""
    out: dict[str, Any] = {"authenticated": False, "users_enabled": settings.USERS_ENABLED,
                           "guest_enabled": False}
    if not settings.USERS_ENABLED:
        return out  # 旧单机模式：无登录概念
    store = _store_or_503()
    if store is None:
        return out
    out["guest_enabled"] = store.guest_enabled()
    auth = request.headers.get("authorization", "")
    token = auth[7:].strip() if auth.startswith("Bearer ") else ""
    identity: Identity | None = store.resolve(token) if token else None
    if identity is None and settings.auth_enabled and secrets.compare_digest(
            auth.encode("utf-8"), f"Bearer {settings.API_AUTH_TOKEN}".encode("utf-8")):
        identity = Identity(ROLE_ADMIN, None, MACHINE_USERNAME)  # 机器主 token 亦视为已登录（常量时间比较，审计 P1-4）
    if identity is not None:
        out.update({"authenticated": True, "username": identity.username,
                    "role": identity.role})
    return out


@router.post("/api/auth/logout")
def logout(request: Request) -> dict[str, Any]:
    """注销当前会话（中间件已验身份；机器主 token 无会话可删，幂等返回）。"""
    store = _store_or_503()
    if store is None:
        return {"logged_out": False}
    auth = request.headers.get("authorization", "")
    token = auth[7:].strip() if auth.startswith("Bearer ") else ""
    return {"logged_out": bool(token and store.logout(token))}
