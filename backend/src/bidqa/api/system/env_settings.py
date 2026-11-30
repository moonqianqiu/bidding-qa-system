"""高级设置端点：GET/PUT /api/system/settings/env（admin-only）。

admin 门禁由中间件按 `/api/system/settings` 前缀统一执行（见 api/middleware.py），
本模块只管 HTTP 形态：校验失败 → 400/4001（字段级 detail），写盘异常 → 500/5001。
**密钥不回传明文**、**不自动重启**（改后需手动重启生效）语义全在 application 层。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from bidqa.application.admin import env_settings as env_app
from bidqa.errors import EC_INTERNAL, EC_VALIDATION, error_body, safe_error

router = APIRouter()


class EnvUpdateRequest(BaseModel):
    updates: dict[str, Any] = Field(default_factory=dict)


@router.get("/api/system/settings/env")
def get_env_settings() -> Any:
    """可编辑配置项（分组 + 白名单 + 密钥仅 is_set）。"""
    return env_app.read_env(env_app.resolve_env_path())


@router.put("/api/system/settings/env")
def put_env_settings(payload: EnvUpdateRequest) -> Any:
    """保存白名单改动：密钥留空=不修改；返回 applied / needs_restart。"""
    try:
        return env_app.update_env(env_app.resolve_env_path(), payload.updates)
    except env_app.EnvUpdateError as exc:
        return JSONResponse(
            status_code=400,
            content=error_body(EC_VALIDATION, "配置校验失败",
                               detail={"errors": exc.errors}))
    except OSError as exc:
        return JSONResponse(
            status_code=500,
            content=error_body(EC_INTERNAL, safe_error(exc)))
