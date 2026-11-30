"""Web 数据入库端点（admin-only；P1：db / knowledge 两条确定性管道）。

- 上传走 **base64 JSON**（沿用 /api/vision 的既有风格，免引入 python-multipart）；
- 端点挂 `/api/system/ingest`，admin 门禁由中间件前缀统一执行；
- `INGEST_WEB_ENABLED=false` → 整组端点 404（功能未开启，对非授权者隐身）；
- 队列满 → 409；超大小/后缀非法 → 4001/413。业务全在 application/ingest/job_manager。
"""

from __future__ import annotations

import base64
import binascii
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from bidqa.application.ingest import job_manager as jm
from bidqa.config import Settings, get_settings
from bidqa.errors import (EC_CONFLICT, EC_NOT_FOUND, EC_PAYLOAD_TOO_LARGE,
                          EC_VALIDATION, error_body)

router = APIRouter()
ALLOWED_BY_KIND: dict[str, tuple[str, ...]] = {
    "db": (".xlsx", ".xls"),
    "knowledge": (".xlsx", ".xls"),
    "pdf": (".pdf", ".txt"),
}


class IngestJobRequest(BaseModel):
    kind: Literal["db", "knowledge", "pdf", "graph"]
    filename: str | None = Field(default=None, max_length=200)   # graph 不需要文件
    content_base64: str | None = Field(default=None)             # graph 不需要文件
    dry_run: bool = True
    sheet: str | None = Field(default=None, max_length=100)
    batch_id: str | None = Field(default=None, max_length=100)
    # PDF/法规：标题、来源类型、来源 URL（可选）
    source_type: str | None = Field(default=None, max_length=50)
    title: str | None = Field(default=None, max_length=200)
    url: str | None = Field(default=None, max_length=1000)
    # F3 上下文摘要（LLM）：先 dry-run 预估 token，确认后带 accept_estimate=true
    summarize: bool = False
    accept_estimate: bool = False
    llm_channel: Literal["batch", "chat"] = "batch"
    # 图谱：范围批次 / 清空重建（破坏性需确认）/ 归一（P2d 才支持）
    scope_batch: str | None = Field(default=None, max_length=100)
    clear: bool = False
    confirm_destructive: bool = False
    normalize: bool = False
    mapping_from_job: str | None = Field(default=None, max_length=64)  # 用预览任务的映射
    mapping_base64: str | None = Field(default=None)                   # 上传修正后的映射 JSON


def _disabled() -> JSONResponse:
    return JSONResponse(status_code=404, content=error_body(EC_NOT_FOUND, "资源不存在"))


def _not_found() -> JSONResponse:
    return JSONResponse(status_code=404, content=error_body(EC_NOT_FOUND, "资源不存在"))


def _public(job: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in job.items() if k != "upload_path"}


@router.get("/api/system/ingest/jobs")
def list_ingest_jobs(limit: int = Query(default=50, ge=1, le=200),
                     settings: Settings = Depends(get_settings)) -> Any:
    if not isinstance(limit, int):
        limit = 50
    if not settings.INGEST_WEB_ENABLED:
        return _disabled()
    return {"jobs": [_public(j) for j in jm.get_manager().list_jobs(limit)]}


@router.get("/api/system/ingest/jobs/{job_id}")
def get_ingest_job(job_id: str, settings: Settings = Depends(get_settings)) -> Any:
    if not settings.INGEST_WEB_ENABLED:
        return _disabled()
    job = jm.get_manager().get(job_id)
    if job is None:
        return _not_found()
    return _public(job)


@router.post("/api/system/ingest/jobs")
def create_ingest_job(payload: IngestJobRequest,
                      settings: Settings = Depends(get_settings)) -> Any:
    if not settings.INGEST_WEB_ENABLED:
        return _disabled()
    params = {"sheet": payload.sheet, "batch_id": payload.batch_id,
              "source_type": payload.source_type, "title": payload.title,
              "url": payload.url, "summarize": payload.summarize,
              "accept_estimate": payload.accept_estimate,
              "llm_channel": payload.llm_channel,
              "scope_batch": payload.scope_batch, "clear": payload.clear,
              "confirm_destructive": payload.confirm_destructive,
              "normalize": payload.normalize,
              "mapping_from_job": payload.mapping_from_job,
              "mapping_base64": payload.mapping_base64}

    if payload.kind == "graph":  # 图谱：无需上传文件（读 PG 业务库）
        name = (payload.filename or "graph").strip() or "graph"
        content = b""
    else:
        if not payload.filename or not payload.content_base64:
            return JSONResponse(status_code=400,
                                content=error_body(EC_VALIDATION, "缺少上传文件"))
        name = payload.filename.strip()
        allowed = ALLOWED_BY_KIND.get(payload.kind, ())
        if not name.lower().endswith(allowed):
            return JSONResponse(status_code=400,
                                content=error_body(EC_VALIDATION, "文件后缀不支持",
                                                   detail={"filename": name,
                                                           "allowed": list(allowed)}))
        try:
            content = base64.b64decode(payload.content_base64, validate=True)
        except (binascii.Error, ValueError):
            return JSONResponse(status_code=400,
                                content=error_body(EC_VALIDATION, "content_base64 非法"))
        max_bytes = max(1, int(settings.INGEST_MAX_UPLOAD_MB)) * 1024 * 1024
        if len(content) > max_bytes:
            return JSONResponse(status_code=413,
                                content=error_body(EC_PAYLOAD_TOO_LARGE, "文件体积超限",
                                                   detail={"max_bytes": max_bytes}))
        if not content:
            return JSONResponse(status_code=400,
                                content=error_body(EC_VALIDATION, "空文件"))
    try:
        job = jm.get_manager().submit(payload.kind, name, content,
                                      dry_run=payload.dry_run, params=params)
    except jm.JobQueueFull:
        return JSONResponse(status_code=409,
                            content=error_body(EC_CONFLICT, "入库队列已满，请稍后再试"))
    return {"id": job["id"], "status": job["status"]}


@router.post("/api/system/ingest/jobs/{job_id}/cancel")
def cancel_ingest_job(job_id: str, settings: Settings = Depends(get_settings)) -> Any:
    if not settings.INGEST_WEB_ENABLED:
        return _disabled()
    return {"cancelled": jm.get_manager().cancel(job_id)}


@router.get("/api/system/ingest/jobs/{job_id}/artifacts/{name}")
def get_ingest_artifact(job_id: str, name: str,
                        settings: Settings = Depends(get_settings)) -> Any:
    if not settings.INGEST_WEB_ENABLED:
        return _disabled()
    path = jm.get_manager().artifact_path(job_id, name)
    if path is None:
        return _not_found()
    return FileResponse(path, media_type="text/plain; charset=utf-8", filename=path.name)
