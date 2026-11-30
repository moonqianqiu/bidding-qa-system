"""Web 数据入库任务管理器（P1：db / knowledge 两条确定性管道）。

设计约束（docs/01 §3.1 / §6；AGENTS 硬约束 4）：
- **单进程 + 守护线程**；有界队列容量=并发上限（默认 1，满即拒、不排队）；
- 作业状态落盘 `data/ingest/jobs/<id>.json`（重启把未完成作业标 `interrupted`，可回看）；
- 进度经回调实时写回（phase/done/total）；取消=协作式（批次之间检查，抛 JobCancelled）；
- 上传文件落 `data/ingest/uploads/<id>/`，文件名清洗防穿越；失败只影响该作业。
- 纯 application 层，不 import FastAPI，可脱离 HTTP 单测。
"""

from __future__ import annotations

import json
import os
import queue
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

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


class IngestJobManager:
    """进程内单例：有界队列 + 守护工作线程 + 状态落盘。"""

    def __init__(self) -> None:
        self._q: queue.Queue[str] = queue.Queue(maxsize=_queue_capacity())
        self._jobs: dict[str, dict[str, Any]] = {}
        self._lock = threading.RLock()
        self._worker: threading.Thread | None = None
        self._recover()

    # ── 生命周期 ──
    def _recover(self) -> None:
        """启动加载历史；把上次未完成的 queued/running 标 interrupted。"""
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
            self._jobs[job["id"]] = job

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
            self._run(job)

    # ── 对外 ──
    def submit(self, kind: str, filename: str, content: bytes, *,
               dry_run: bool, params: dict[str, Any] | None = None) -> dict[str, Any]:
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
        }
        with self._lock:
            self._jobs[job_id] = job
            self._persist(job)
        try:
            self._q.put_nowait(job_id)
        except queue.Full:
            with self._lock:
                self._jobs.pop(job_id, None)
            raise JobQueueFull("入库队列已满，请稍后再试") from None
        self._ensure_worker()
        return job

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            return self._jobs.get(job_id)

    def list_jobs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            jobs = sorted(self._jobs.values(),
                          key=lambda j: j.get("created_at") or "", reverse=True)
        return jobs[:max(1, min(limit, 200))]

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.get("status") in TERMINAL:
                return False
            job["cancel_requested"] = True
            self._persist(job)
            return True

    def artifact_path(self, job_id: str, name: str) -> Path | None:
        job = self.get(job_id)
        if job is None:
            return None
        base = _uploads_dir() / job_id / "artifacts"
        target = base / Path(str(name).replace("\\", "/")).name
        return target if target.is_file() else None

    # ── 执行 ──
    def _run(self, job: dict[str, Any]) -> None:
        with self._lock:
            job["status"] = RUNNING
            job["started_at"] = _now()
            job["progress"] = {"phase": "start", "done": 0, "total": 0}
            self._persist(job)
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
                self._persist(job)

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
        return progress

    def _persist(self, job: dict[str, Any]) -> None:
        path = _jobs_dir() / f"{job['id']}.json"
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(job, ensure_ascii=False, default=str), encoding="utf-8")
        os.replace(tmp, path)


# ── 管道执行（两条确定性管道；测试可 monkeypatch 本函数）──
def _execute_job(job: dict[str, Any],
                 progress: Callable[..., None]) -> dict[str, Any]:
    upload = job["upload_path"]
    params = job.get("params") or {}
    batch_id = str(params.get("batch_id") or f"web-{job['id']}")
    if job["kind"] == "db":
        from bidqa.database.factory import build_bp_repo
        from bidqa.ingest.db_import import import_db

        repo = build_bp_repo()
        if repo is None:
            raise RuntimeError("PostgreSQL 未配置/不可用")
        progress(0, 0, "parse")
        result = import_db(upload, repo, batch_id, dry_run=job["dry_run"],
                           sheet=params.get("sheet"),
                           on_progress=lambda d, t: progress(d, t, "write"))
        _write_artifacts(job, warnings=result.get("warnings"))
        return result

    if job["kind"] == "knowledge":
        from bidqa.ingest.faq_excel import load_faq_chunks
        progress(0, 0, "parse")
        chunks, errors = load_faq_chunks(upload, batch_id)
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

    raise RuntimeError(f"不支持的入库类型: {job['kind']}")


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
