"""Web 数据入库端点（admin-only；P1：db / knowledge 两条确定性管道）。

- 上传走 **base64 JSON**（沿用 /api/vision 的既有风格，免引入 python-multipart）；
- 端点挂 `/api/system/ingest`，admin 门禁由中间件前缀统一执行；
- `INGEST_WEB_ENABLED=false` → 整组端点 404（功能未开启，对非授权者隐身）；
- 队列满 → 409；超大小/后缀非法 → 4001/413。业务全在 application/ingest/job_manager。
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import csv
import io
import json
import time
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import (FileResponse, JSONResponse, Response,
                               StreamingResponse)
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
    mapping_from_job: str | None = Field(default=None, max_length=12,
                                         pattern=r"^[0-9a-f]{12}$")  # 用预览任务的映射
    mapping_base64: str | None = Field(default=None)                   # 上传修正后的映射 JSON


def _disabled() -> JSONResponse:
    return JSONResponse(status_code=404, content=error_body(EC_NOT_FOUND, "资源不存在"))


def _not_found() -> JSONResponse:
    return JSONResponse(status_code=404, content=error_body(EC_NOT_FOUND, "资源不存在"))


def _public(job: dict[str, Any]) -> dict[str, Any]:
    """对外视图：去掉服务器路径与超大入参（mapping_base64 只在 worker 内存里用）。"""
    out = {k: v for k, v in job.items() if k != "upload_path"}
    params = out.get("params")
    if isinstance(params, dict) and "mapping_base64" in params:
        out["params"] = {k: v for k, v in params.items() if k != "mapping_base64"}
    return out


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
def create_ingest_job(payload: IngestJobRequest, request: Request,
                      settings: Settings = Depends(get_settings)) -> Any:
    if not settings.INGEST_WEB_ENABLED:
        return _disabled()
    identity = getattr(request.state, "identity", None)
    operator = str(getattr(identity, "username", "") or "")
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

    max_bytes = max(1, int(settings.INGEST_MAX_UPLOAD_MB)) * 1024 * 1024
    # mapping_base64 不落盘但会进请求体/内存；按同一上限做 base64 长度预检（4/3 膨胀）。
    if payload.mapping_base64 and len(payload.mapping_base64) > max_bytes * 4 // 3 + 8:
        return JSONResponse(status_code=413,
                            content=error_body(EC_PAYLOAD_TOO_LARGE, "映射文件体积超限",
                                               detail={"max_bytes": max_bytes}))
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
        if len(content) > max_bytes:
            return JSONResponse(status_code=413,
                                content=error_body(EC_PAYLOAD_TOO_LARGE, "文件体积超限",
                                                   detail={"max_bytes": max_bytes}))
        if not content:
            return JSONResponse(status_code=400,
                                content=error_body(EC_VALIDATION, "空文件"))
    try:
        job = jm.get_manager().submit(payload.kind, name, content,
                                      dry_run=payload.dry_run, params=params,
                                      operator=operator)
    except jm.JobQueueFull:
        return JSONResponse(status_code=409,
                            content=error_body(EC_CONFLICT, "入库队列已满，请稍后再试"))
    return {"id": job["id"], "status": job["status"]}


def _sse(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.get("/api/system/ingest/jobs/{job_id}/events")
async def ingest_events(job_id: str,
                        settings: Settings = Depends(get_settings)) -> Any:
    """SSE 实时日志 + 进度（读 job 日志文件尾随；终态发 done 后结束）。"""
    if not settings.INGEST_WEB_ENABLED:
        return _disabled()
    mgr = jm.get_manager()
    if mgr.get(job_id) is None:
        return _not_found()
    log_path = mgr.log_path(job_id)

    async def gen():
        pos = 0
        last_progress: Any = None
        last_ping = time.monotonic()
        while True:
            job = mgr.get(job_id)
            if job is None:
                return
            if log_path.exists():
                try:
                    with log_path.open("r", encoding="utf-8", errors="replace") as fh:
                        fh.seek(pos)
                        chunk = fh.read()
                        pos = fh.tell()
                except OSError:
                    chunk = ""
                for line in chunk.splitlines():
                    yield _sse({"type": "log", "line": line})
            progress = (job.get("status"), job.get("progress"))
            if progress != last_progress:
                last_progress = progress
                yield _sse({"type": "progress", "status": job.get("status"),
                            "progress": job.get("progress")})
            if job.get("status") in jm.TERMINAL:
                yield _sse({"type": "done", "status": job.get("status")})
                return
            if time.monotonic() - last_ping > 15:
                last_ping = time.monotonic()
                yield _sse({"type": "ping"})
            await asyncio.sleep(0.8)

    return StreamingResponse(
        gen(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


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


# ── 任务审计报表（操作人/耗时/结果摘要；CSV 导出）──
def _audit_row(job: dict[str, Any]) -> dict[str, Any]:
    result = job.get("result") or {}
    summary: dict[str, Any] = {}
    for key in ("rows", "chunks", "total", "upserted", "written", "mapping_items",
                "review_items", "mapping_source", "engine", "estimate_only"):
        if key in result:
            summary[key] = result[key]
    if isinstance(result.get("rejected"), list):
        summary["rejected"] = len(result["rejected"])
    estimate = result.get("estimate")
    if isinstance(estimate, dict) and "tokens_total" in estimate:
        summary["estimate_tokens"] = estimate["tokens_total"]
    return {
        "id": job.get("id", ""),
        "operator": job.get("operator", ""),
        "kind": job.get("kind", ""),
        "filename": job.get("filename", ""),
        "status": job.get("status", ""),
        "dry_run": job.get("dry_run", False),
        "created_at": job.get("created_at"),
        "started_at": job.get("started_at"),
        "finished_at": job.get("finished_at"),
        "elapsed_ms": job.get("elapsed_ms"),
        "summary": summary,
        "artifacts": job.get("artifacts") or [],
        "error": job.get("error", ""),
    }


def _audit_csv(rows: list[dict[str, Any]]) -> Response:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["id", "operator", "kind", "filename", "status", "dry_run",
                     "created_at", "started_at", "finished_at", "elapsed_ms",
                     "summary", "artifacts", "error"])
    for row in rows:
        writer.writerow([
            row["id"], row["operator"], row["kind"], row["filename"], row["status"],
            row["dry_run"], row["created_at"] or "", row["started_at"] or "",
            row["finished_at"] or "", row["elapsed_ms"] if row["elapsed_ms"] is not None else "",
            json.dumps(row["summary"], ensure_ascii=False),
            ",".join(row["artifacts"]), row["error"],
        ])
    return Response(
        content="\ufeff" + buf.getvalue(),  # BOM：Excel 打开中文不乱码
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="ingest_audit.csv"'},
    )


@router.get("/api/system/ingest/audit")
def ingest_audit(limit: int = Query(default=100, ge=1, le=500),
                 kind: str | None = Query(default=None),
                 status: str | None = Query(default=None),
                 operator: str | None = Query(default=None),
                 fmt: str | None = Query(default=None, alias="format"),
                 settings: Settings = Depends(get_settings)) -> Any:
    if not isinstance(limit, int):
        limit = 100
    if not settings.INGEST_WEB_ENABLED:
        return _disabled()
    rows: list[dict[str, Any]] = []
    for job in jm.get_manager().list_jobs(200):
        if kind and job.get("kind") != kind:
            continue
        if status and job.get("status") != status:
            continue
        if operator and operator not in str(job.get("operator") or ""):
            continue
        rows.append(_audit_row(job))
        if len(rows) >= limit:
            break
    if fmt == "csv":
        return _audit_csv(rows)
    return {"rows": rows, "total": len(rows)}
