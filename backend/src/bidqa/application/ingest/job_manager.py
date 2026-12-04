"""Web 数据入库任务管理器（P1：db / knowledge 两条确定性管道）。

设计约束（docs/01 §3.1 / §6；AGENTS 硬约束 4）：
- **单进程 + 守护线程**；有界队列容量=并发上限（默认 1，满即拒、不排队）；
- 作业状态落盘 `data/ingest/jobs/<id>.json`（重启把未完成作业标 `interrupted`，可回看）；
- 进度经回调实时写回（phase/done/total）；取消=协作式（批次之间检查，抛 JobCancelled）；
- 上传文件落 `data/ingest/uploads/<id>/`，文件名清洗防穿越；失败只影响该作业。
- 纯 application 层，不 import FastAPI，可脱离 HTTP 单测。
"""

from __future__ import annotations

import base64
import binascii
import heapq
import json
import logging
import os
import queue
import re
import shutil
import threading
import time
import uuid
from collections.abc import Callable
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger("bidqa.ingest")

# 状态
QUEUED = "queued"
RUNNING = "running"
SUCCEEDED = "succeeded"
FAILED = "failed"
CANCELLED = "cancelled"
INTERRUPTED = "interrupted"
TERMINAL = (SUCCEEDED, FAILED, CANCELLED, INTERRUPTED)


class JobQueueFull(RuntimeError):
    """队列已满（满即拒，不排队——硬约束 4）。"""


class JobCancelled(RuntimeError):
    """作业被请求取消（协作式，回调点抛出）。"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _persist_view(job: dict[str, Any]) -> dict[str, Any]:
    """落盘投影：剔除只服务本次执行的超大入参（mapping_base64 可达 MB 级）。"""
    params = job.get("params")
    if not isinstance(params, dict) or "mapping_base64" not in params:
        return job
    return {**job, "params": {k: v for k, v in params.items() if k != "mapping_base64"}}


def _snapshot(job: dict[str, Any]) -> dict[str, Any]:
    """对外快照：剔除 mapping_base64，并深拷贝可变子树。

    get()/list_jobs() 此前直接返回内存作业对象，API 层拿到活引用；worker 同时改
    status/progress 时可能读到半更新状态，调用方误改还会污染真实作业。
    """
    view = _persist_view(job)
    return {
        **view,
        "params": dict(view.get("params") or {}),
        "progress": deepcopy(view.get("progress") or {}),
        "result": deepcopy(view.get("result")),
        "artifacts": deepcopy(view.get("artifacts") or []),
    }


def _root() -> Path:
    """data/ingest 根：`BIDQA_INGEST_DIR` 覆盖（测试用）/ 仓库 data/ingest。"""
    override = os.environ.get("BIDQA_INGEST_DIR", "").strip()
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[5] / "data" / "ingest"


def _jobs_dir() -> Path:
    d = _root() / "jobs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _uploads_dir() -> Path:
    d = _root() / "uploads"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _queue_capacity() -> int:
    raw = os.environ.get("BIDQA_INGEST_QUEUE_CAPACITY", "1").strip()
    try:
        return max(1, int(raw))
    except ValueError:
        return 1


def _memory_capacity() -> int:
    """内存保留的作业上限（默认 200）：状态文件仍全量落盘，列表/详情只服务近期。"""
    raw = os.environ.get("BIDQA_INGEST_MAX_JOBS", "200").strip()
    try:
        return max(1, int(raw))
    except ValueError:
        return 200


class IngestJobManager:
    """进程内单例：有界队列 + 守护工作线程 + 状态落盘。"""

    def __init__(self) -> None:
        self._q: queue.Queue[str] = queue.Queue(maxsize=_queue_capacity())
        self._jobs: dict[str, dict[str, Any]] = {}
        self._lock = threading.RLock()
        self._worker: threading.Thread | None = None
        self._log_last: dict[str, tuple[Any, ...]] = {}
        self._recover()

    # ── 生命周期 ──
    def _recover(self) -> None:
        """启动加载历史；把上次未完成的 queued/running 标 interrupted。

        内存只保留最近 `_memory_capacity()` 条（按 created_at），避免历史作业无限
        读进进程；状态 JSON 不删，仍可人工回看。所有历史都要先判 interrupted。
        """
        loaded: list[tuple[str, str, dict[str, Any]]] = []
        for path in _jobs_dir().glob("*.json"):
            try:
                job = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(job, dict) or not job.get("id"):
                continue
            if job.get("status") in (QUEUED, RUNNING):
                job["status"] = INTERRUPTED
                job["finished_at"] = _now()
                job["error"] = "服务重启，作业中断"
                self._persist(job)
                self._audit("interrupted", job)
            # 小顶堆只保留最近 N 条：历史再多，进程内字典也不会全量驻留。
            heapq.heappush(loaded, (str(job.get("created_at") or ""), str(job["id"]), job))
            if len(loaded) > _memory_capacity():
                heapq.heappop(loaded)
        self._jobs = {j["id"]: j for _, _, j in loaded}

    def _prune_locked(self) -> None:
        """按 created_at 淘汰最旧的**终态**作业（须持锁）：运行中/排队中永不淘汰。"""
        limit = _memory_capacity()
        if len(self._jobs) <= limit:
            return
        for job in sorted(self._jobs.values(), key=lambda j: j.get("created_at") or ""):
            if len(self._jobs) <= limit:
                break
            if job.get("status") not in TERMINAL:
                continue
            job_id = str(job.get("id") or "")
            self._jobs.pop(job_id, None)
            self._log_last.pop(job_id, None)

    def _ensure_worker(self) -> None:
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._loop, daemon=True,
                                            name="ingest-worker")
            self._worker.start()

    def _loop(self) -> None:
        while True:
            job_id = self._q.get()
            with self._lock:
                job = self._jobs.get(job_id)
            if job is None:
                continue
            try:
                self._run(job)
            except Exception as exc:  # 单作业兜底：任何异常都不能杀死唯一 worker
                logger.exception("ingest worker 兜底捕获作业异常 id=%s", job_id)
                with self._lock:
                    if job.get("status") not in TERMINAL:
                        job["status"] = FAILED
                        job["error"] = f"{type(exc).__name__}: {str(exc)[:400]}"
                        job["finished_at"] = _now()
                    try:
                        self._persist(job)
                    except Exception:  # 落盘仍失败也不能退出循环
                        logger.exception("ingest worker 兜底落盘失败 id=%s", job_id)

    # ── 对外 ──
    def submit(self, kind: str, filename: str, content: bytes, *,
               dry_run: bool, params: dict[str, Any] | None = None,
               operator: str = "") -> dict[str, Any]:
        job_id = uuid.uuid4().hex[:12]
        safe_name = Path(str(filename).replace("\\", "/")).name or "upload.xlsx"
        updir = _uploads_dir() / job_id
        updir.mkdir(parents=True, exist_ok=True)
        upload_path = updir / safe_name
        upload_path.write_bytes(content)
        job: dict[str, Any] = {
            "id": job_id,
            "kind": kind,
            "filename": safe_name,
            "status": QUEUED,
            "dry_run": bool(dry_run),
            "params": dict(params or {}),
            "created_at": _now(),
            "started_at": None,
            "finished_at": None,
            "progress": {"phase": "queued", "done": 0, "total": 0},
            "result": None,
            "error": "",
            "cancel_requested": False,
            "upload_path": str(upload_path),
            "artifacts": [],
            "operator": operator or "",
            "elapsed_ms": None,
        }
        with self._lock:
            self.log_path(job_id).write_text("", encoding="utf-8")
            self._jobs[job_id] = job
            self._persist(job)
            self._audit("created", job)
            self._log(job_id, f"job created kind={kind} dry_run={bool(dry_run)} file={safe_name}")
            self._prune_locked()
        try:
            self._q.put_nowait(job_id)
        except queue.Full:
            # 队列满=不排队：连同刚建的上传目录/状态文件一起回收，别留孤儿文件。
            with self._lock:
                self._jobs.pop(job_id, None)
                self._log_last.pop(job_id, None)
            shutil.rmtree(updir, ignore_errors=True)
            for path in (self.log_path(job_id), _jobs_dir() / f"{job_id}.json"):
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    logger.warning("队列满清理失败 path=%s", path, exc_info=True)
            raise JobQueueFull("入库队列已满，请稍后再试") from None
        self._ensure_worker()
        return job

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return _snapshot(job) if job is not None else None

    def list_jobs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            jobs = sorted(self._jobs.values(),
                          key=lambda j: j.get("created_at") or "", reverse=True)
            return [_snapshot(j) for j in jobs[:max(1, min(limit, 200))]]

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.get("status") in TERMINAL:
                return False
            job["cancel_requested"] = True
            self._persist(job)
            self._audit("cancel_requested", job)
            self._log(job_id, "cancel requested")
            return True

    def log_path(self, job_id: str) -> Path:
        return _jobs_dir() / f"{job_id}.log"

    def _log(self, job_id: str, line: str) -> None:
        """作业日志（SSE /jobs/{id}/events 读取此文件；失败不影响作业）。"""
        try:
            with self.log_path(job_id).open("a", encoding="utf-8") as fh:
                fh.write(f"[{datetime.now():%H:%M:%S}] {line}\n")
        except Exception:
            pass

    def artifact_path(self, job_id: str, name: str) -> Path | None:
        job = self.get(job_id)
        if job is None:
            return None
        base = _uploads_dir() / job_id / "artifacts"
        target = base / Path(str(name).replace("\\", "/")).name
        return target if target.is_file() else None

    # ── 执行 ──
    def _run(self, job: dict[str, Any]) -> None:
        t0 = time.perf_counter()
        with self._lock:
            job["status"] = RUNNING
            job["started_at"] = _now()
            job["progress"] = {"phase": "start", "done": 0, "total": 0}
            self._persist(job)
            self._audit("started", job)
            self._log(job["id"], "job started")
        try:
            result = _execute_job(job, self._make_progress(job))
            with self._lock:
                job["result"] = result
                job["status"] = SUCCEEDED
                job["progress"] = {**job["progress"], "phase": "done"}
        except JobCancelled:
            with self._lock:
                job["status"] = CANCELLED
                job["error"] = "已取消"
        except Exception as exc:  # noqa: BLE001 —— 单作业失败不拖垮服务
            with self._lock:
                job["status"] = FAILED
                job["error"] = f"{type(exc).__name__}: {str(exc)[:400]}"
        finally:
            with self._lock:
                job["finished_at"] = _now()
                job["elapsed_ms"] = int((time.perf_counter() - t0) * 1000)
                self._persist(job)
                self._audit(str(job.get("status") or "finished"), job)
                if job.get("status") == SUCCEEDED:
                    self._log(job["id"], f"job succeeded elapsed_ms={job['elapsed_ms']}")
                elif job.get("status") == FAILED:
                    self._log(job["id"], f"job failed: {job.get('error')}")
                elif job.get("status") == CANCELLED:
                    self._log(job["id"], "job cancelled")

    def _make_progress(self, job: dict[str, Any]) -> Callable[..., None]:
        def progress(done: int, total: int, phase: str | None = None) -> None:
            with self._lock:
                if job.get("cancel_requested"):
                    raise JobCancelled()
                job["progress"] = {
                    "phase": phase or job["progress"].get("phase") or "running",
                    "done": int(done),
                    "total": int(total),
                }
                self._persist(job)
                key = (job["progress"]["phase"], int(done), int(total))
                if key != self._log_last.get(job["id"]) and not (done == 0 and total == 0):
                    self._log_last[job["id"]] = key
                    self._log(job["id"], f"[{key[0]}] {done}/{total}")
        return progress

    def _persist(self, job: dict[str, Any]) -> None:
        """原子落盘；失败只记日志，不向 worker 抛（否则一次磁盘错误会杀死唯一线程）。

        `mapping_base64` 只服务本次执行的入参，可能 MB 级；落盘投影剔除，避免每次
        进度回调都重写整段 base64。重启后未完成作业本来就会标 interrupted，不需要它。
        """
        path = _jobs_dir() / f"{job['id']}.json"
        tmp = path.with_suffix(".json.tmp")
        try:
            tmp.write_text(json.dumps(_persist_view(job), ensure_ascii=False, default=str),
                           encoding="utf-8")
            os.replace(tmp, path)
        except OSError as exc:
            logger.warning("ingest 作业落盘失败 id=%s: %s: %s",
                           job.get("id"), type(exc).__name__, str(exc)[:200])
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def _audit(self, event: str, job: dict[str, Any]) -> None:
        """追加只写审计流水（不写文件内容/密钥；mapping_base64 必须剔除）。"""
        try:
            params = {k: v for k, v in (job.get("params") or {}).items()
                      if k != "mapping_base64"}
            record = {"ts": _now(), "event": event, "id": job.get("id"),
                      "kind": job.get("kind"), "operator": job.get("operator", ""),
                      "filename": job.get("filename", ""), "status": job.get("status", ""),
                      "dry_run": job.get("dry_run"), "params": params}
            path = _root() / "audit.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        except Exception:  # 审计失败不影响作业
            pass


def _normalize_chat(params: dict[str, Any]) -> Any:
    """归一用的 LLM 客户端：默认数据加工批量通道，chat 可切主模型槽。"""
    if str(params.get("llm_channel") or "batch") == "chat":
        from bidqa.clients.chat_factory import build_chat_for
        return build_chat_for(None)
    from bidqa.clients.chat_factory import build_subject_batch_chat
    return build_subject_batch_chat()


def _artifacts_dir(job_id: str) -> Path:
    d = _uploads_dir() / job_id / "artifacts"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _collect_graph_artifacts(job: dict[str, Any], result: dict[str, Any]) -> None:
    """把 build_graph 落在 data/processed 的映射/复核产物拷进 job artifacts 供下载。"""
    base = _artifacts_dir(job["id"])
    for key, name in (("mapping_json", "mapping.json"), ("review_csv", "review.csv")):
        src = result.get(key)
        if src and Path(str(src)).is_file():
            shutil.copy2(str(src), base / name)
            if name not in job["artifacts"]:
                job["artifacts"].append(name)
        result.pop(key, None)
    result["mapping_available"] = "mapping.json" in job["artifacts"]


def _artifact_mapping_path(job_id: str) -> Path | None:
    """预览任务映射产物路径；job_id 必须是 12 位小写 hex（uuid4().hex[:12]），
    否则 `../` 可把路径带出 uploads 根（P2-9）。"""
    if not re.fullmatch(r"[0-9a-f]{12}", job_id):
        return None
    base = _uploads_dir().resolve()
    p = (base / job_id / "artifacts" / "mapping.json").resolve()
    if base not in p.parents:
        return None
    return p if p.is_file() else None


def _write_uploaded_mapping(job: dict[str, Any], mapping_b64: Any) -> Path:
    """解码上传的修正映射 → artifacts/mapping_uploaded.json，并做字段校验。"""
    from bidqa.ingest.graph_build import load_mapping_file

    try:
        raw = base64.b64decode(str(mapping_b64), validate=True)
    except (binascii.Error, ValueError):
        raise RuntimeError("映射文件 base64 非法") from None
    path = _artifacts_dir(job["id"]) / "mapping_uploaded.json"
    path.write_bytes(raw)
    try:
        load_mapping_file(path)  # 字段/值校验（非法 → ValueError）
    except Exception as exc:
        raise RuntimeError(f"映射文件非法: {str(exc)[:200]}") from exc
    if "mapping_uploaded.json" not in job["artifacts"]:
        job["artifacts"].append("mapping_uploaded.json")
    return path


# ── 管道执行（确定性/LLM 管道；测试可 monkeypatch _execute_job）──
# 每个 kind 一个函数：公共的 upload/params/batch_id 只解析一次，分支内不再重复判 kind。
def _execute_job(job: dict[str, Any],
                 progress: Callable[..., None]) -> dict[str, Any]:
    handlers: dict[str, Callable[[dict[str, Any], Callable[..., None]], dict[str, Any]]] = {
        "db": _run_db_job,
        "pdf": _run_pdf_job,
        "knowledge": _run_knowledge_job,
        "graph": _run_graph_job,
    }
    handler = handlers.get(str(job.get("kind")))
    if handler is None:
        raise RuntimeError(f"不支持的入库类型: {job.get('kind')}")
    return handler(job, progress)


def _run_db_job(job: dict[str, Any], progress: Callable[..., None]) -> dict[str, Any]:
    from bidqa.database.factory import build_bp_repo
    from bidqa.ingest.db_import import import_db

    params = job.get("params") or {}
    batch_id = str(params.get("batch_id") or f"web-{job['id']}")
    repo = build_bp_repo()
    if repo is None:
        raise RuntimeError("PostgreSQL 未配置/不可用")
    progress(0, 0, "parse")
    result = import_db(job["upload_path"], repo, batch_id, dry_run=job["dry_run"],
                       sheet=params.get("sheet"),
                       on_progress=lambda d, t: progress(d, t, "write"))
    _write_artifacts(job, warnings=result.get("warnings"))
    return result


def _run_pdf_job(job: dict[str, Any], progress: Callable[..., None]) -> dict[str, Any]:
    from bidqa.application.image.ocr import build_page_ocr
    from bidqa.config import get_settings
    from bidqa.database.qdrant import Chunk
    from bidqa.ingest.enhance_split import (enhance_blocks, estimate_cost,
                                            split_markdown, to_ingest_blocks)
    from bidqa.ingest.pdf_parse import parse_pdf, parse_txt

    upload = job["upload_path"]
    params = job.get("params") or {}
    batch_id = str(params.get("batch_id") or f"web-{job['id']}")
    progress(0, 0, "parse")
    if str(upload).lower().endswith(".txt"):
        doc = parse_txt(upload)              # .txt 直入（零外部调用）
    else:
        settings = get_settings()
        # 本地通道的空页 OCR：复用 OCR 槽位（未配置=None，不 OCR）
        doc = parse_pdf(upload, api_key=(settings.MINERU_API_KEY or None),
                        ocr_page=build_page_ocr(),
                        max_ocr_pages=settings.PDF_OCR_MAX_PAGES)
    progress(0, 0, "split")
    blocks = split_markdown(doc["markdown"])
    summarize = bool(params.get("summarize"))   # F3 上下文摘要（LLM，付费）
    estimate: dict[str, Any] | None = None
    if summarize:  # 预估：dry-run 也返回；真跑必须 accept_estimate=true
        tin, tout, total = estimate_cost(len(blocks))
        estimate = {"blocks": len(blocks), "tokens_in": tin,
                    "tokens_out": tout, "tokens_total": total}
    title = str(params.get("title") or Path(str(upload)).stem)
    if job["dry_run"]:
        return {"dry_run": True, "chunks": len(blocks), "engine": doc.get("engine"),
                "degraded": doc.get("degraded", ""), "summarize": summarize,
                "estimate": estimate,
                "ocr_pages": len(doc.get("ocr_pages") or []),
                "ocr_failed_pages": len(doc.get("ocr_failed_pages") or []),
                "empty_pages": len(doc.get("empty_pages") or []),
                "sample": [b.text[:60] for b in blocks[:5]]}
    if summarize:
        if not bool(params.get("accept_estimate")):
            raise RuntimeError(
                "LLM 摘要需先 dry-run 预估 token，并在确认后带 accept_estimate=true 再运行")
        channel = str(params.get("llm_channel") or "batch")
        if channel == "chat":
            from bidqa.clients.chat_factory import build_chat_for
            chat = build_chat_for(None)
        else:
            from bidqa.clients.chat_factory import build_subject_batch_chat
            chat = build_subject_batch_chat()
        if chat is None:
            raise RuntimeError(
                "数据加工模型未配置（SUBJECT_BATCH_* 或主模型），无法生成上下文摘要")
        progress(0, len(blocks), "summarize")
        blocks = enhance_blocks(blocks, chat,
                                on_progress=lambda d, t: progress(d, t, "summarize"))
        if estimate is not None:
            estimate = {**estimate, "chat_model": str(getattr(chat, "model", ""))}
    chunks = [Chunk(**p) for p in to_ingest_blocks(
        blocks, source_type=str(params.get("source_type") or "法规"),
        title=title, batch_id=batch_id, url=str(params.get("url") or ""))]
    from bidqa.database.factory import build_repo
    from bidqa.ingest.embed_store import ingest_chunks
    from bidqa.rag.factory import build_embedding

    repo = build_repo()
    repo.ensure_collection()
    progress(0, len(chunks), "embed")
    report = ingest_chunks(repo, chunks, build_embedding(),
                           on_progress=lambda d, t: progress(d, t, "embed"))
    _write_artifacts(job, rejected=report.rejected)
    return {"dry_run": False, "total": report.total, "rejected": report.rejected,
            "upserted": report.upserted, "embedded": report.embedded,
            "sparse_written": report.sparse_written,
            "collection_count": repo.count(), "chunks": len(chunks),
            "engine": doc.get("engine"), "degraded": doc.get("degraded", ""),
            "ocr_pages": len(doc.get("ocr_pages") or []),
            "ocr_failed_pages": len(doc.get("ocr_failed_pages") or []),
            "empty_pages": len(doc.get("empty_pages") or []),
            "summarize": summarize, "estimate": estimate}


def _run_knowledge_job(job: dict[str, Any],
                       progress: Callable[..., None]) -> dict[str, Any]:
    from bidqa.ingest.faq_excel import load_faq_chunks

    params = job.get("params") or {}
    batch_id = str(params.get("batch_id") or f"web-{job['id']}")
    progress(0, 0, "parse")
    chunks, errors = load_faq_chunks(job["upload_path"], batch_id)
    if job["dry_run"]:
        return {"dry_run": True, "chunks": len(chunks), "errors": errors[:20],
                "sample": [c.title[:60] for c in chunks[:5]]}
    from bidqa.database.factory import build_repo
    from bidqa.ingest.embed_store import ingest_chunks
    from bidqa.rag.factory import build_embedding

    repo = build_repo()
    repo.ensure_collection()
    progress(0, len(chunks), "embed")
    report = ingest_chunks(repo, chunks, build_embedding(),
                           on_progress=lambda d, t: progress(d, t, "embed"))
    _write_artifacts(job, rejected=report.rejected)
    return {"dry_run": False, "total": report.total, "rejected": report.rejected,
            "upserted": report.upserted, "embedded": report.embedded,
            "sparse_written": report.sparse_written,
            "collection_count": repo.count()}


def _run_graph_job(job: dict[str, Any],
                   progress: Callable[..., None]) -> dict[str, Any]:
    from bidqa.database.factory import build_neo, build_pg
    from bidqa.ingest import graph_build as gb

    params = job.get("params") or {}
    clear = bool(params.get("clear"))
    if clear and not bool(params.get("confirm_destructive")):
        raise RuntimeError("清空重建是破坏性操作，需确认（confirm_destructive=true）")
    scope_batch = str(params.get("scope_batch") or "") or None
    batch = str(params.get("batch_id") or f"web-{job['id']}")
    normalize = bool(params.get("normalize"))
    mapping_from_job = str(params.get("mapping_from_job") or "") or None
    mapping_b64 = params.get("mapping_base64") or None

    # 1) 归一：未带 accept_estimate → 只估算（不调模型）；确认后 → LLM 预览（必须 dry-run）
    if normalize:
        pg = build_pg()
        if pg is None:
            raise RuntimeError("PostgreSQL 未配置或不可用")
        progress(0, 0, "read")
        if not bool(params.get("accept_estimate")):
            rows = gb.load_rows(pg, scope_batch)
            estimate = gb.estimate_normalize(gb.extract_entities(rows))
            return {"dry_run": True, "estimate_only": True, "rows": len(rows),
                    "batch_scope": scope_batch, "estimate": estimate,
                    "mapping_source": "estimate"}
        if not job["dry_run"]:
            raise RuntimeError("实体归一需先预览映射并复核，再应用建图（不能直接写库）")
        chat = _normalize_chat(params)
        if chat is None:
            raise RuntimeError("数据加工模型未配置（SUBJECT_BATCH_* 或主模型）")
        neo = build_neo()
        if neo is None:
            raise RuntimeError("Neo4j 未配置或不可用")
        progress(0, 0, "normalize")
        result = gb.build_graph(
            pg, neo, chat=chat, batch=batch, dry_run=True, clear=False,
            normalize=True, scope_batch=scope_batch,
            on_progress=lambda d, t: progress(d, t, "normalize"))
        _collect_graph_artifacts(job, result)
        result.pop("mapping", None)
        result.pop("review", None)
        return result

    # 2) 应用：上传修正映射 > 预览任务产物 > 恒等映射（后两种零模型调用）
    mapping_path = None
    mapping_source = "identity"
    if mapping_b64:
        mapping_path = _write_uploaded_mapping(job, mapping_b64)
        mapping_source = "uploaded"
    elif mapping_from_job:
        mapping_path = _artifact_mapping_path(mapping_from_job)
        if mapping_path is None:
            raise RuntimeError("找不到该预览任务的映射产物（mapping.json）")
        mapping_source = "preview"
    pg, neo = build_pg(), build_neo()
    if pg is None or neo is None:
        raise RuntimeError("PostgreSQL/Neo4j 未配置或不可用")
    progress(0, 0, "read")
    phase = "read" if job["dry_run"] else "write"
    result = gb.build_graph(
        pg, neo, chat=None, batch=batch, dry_run=job["dry_run"], clear=clear,
        normalize=False, mapping_file=mapping_path, scope_batch=scope_batch,
        on_progress=lambda d, t: progress(d, t, phase))
    result["mapping_source"] = mapping_source
    result.pop("mapping", None)
    result.pop("review", None)
    return result


def _write_artifacts(job: dict[str, Any], *, rejected: list[str] | None = None,
                     warnings: list[str] | None = None) -> None:
    base = _uploads_dir() / job["id"] / "artifacts"
    base.mkdir(parents=True, exist_ok=True)
    if rejected:
        (base / "rejected.txt").write_text("\n".join(rejected), encoding="utf-8")
        job["artifacts"].append("rejected.txt")
    if warnings:
        (base / "warnings.txt").write_text("\n".join(warnings), encoding="utf-8")
        job["artifacts"].append("warnings.txt")


# ── 单例 ──
_manager: IngestJobManager | None = None
_manager_lock = threading.Lock()


def get_manager() -> IngestJobManager:
    global _manager
    with _manager_lock:
        if _manager is None:
            _manager = IngestJobManager()
        return _manager


def reset_manager() -> None:
    """测试隔离口：丢弃单例（下次 get_manager 按当前环境重建）。"""
    global _manager
    with _manager_lock:
        _manager = None
