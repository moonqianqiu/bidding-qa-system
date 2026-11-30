"""Web 数据入库（P1）：任务管理器单测 + /api/system/ingest 契约测试。

红线：所有落盘指向 tmp_path（BIDQA_INGEST_DIR），绝不碰真实 data/ingest；
管道执行用 fake `_execute_job`，不碰真实库/嵌入。
"""

from __future__ import annotations

import base64
import json
import time

import pytest
from fastapi.testclient import TestClient

from bidqa.application.ingest import job_manager as jm
from bidqa.main import create_app


@pytest.fixture(autouse=True)
def _iso(tmp_path, monkeypatch):
    monkeypatch.setenv("BIDQA_INGEST_DIR", str(tmp_path / "ingest"))
    monkeypatch.setenv("BIDQA_INGEST_QUEUE_CAPACITY", "1")
    jm.reset_manager()
    yield
    jm.reset_manager()


def _wait(getter, pred, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        job = getter()
        if pred(job):
            return job
        time.sleep(0.02)
    raise AssertionError(f"超时未达预期，最后={getter()}")


def _fake_exec(job, progress):
    progress(1, 2, "write")
    progress(2, 2, "write")
    return {"ok": True, "kind": job["kind"], "rows": 2}


# ── 任务管理器 ──
def test_manager_runs_and_persists(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(jm, "_execute_job", _fake_exec)
    mgr = jm.get_manager()
    job = mgr.submit("db", "a.xlsx", b"hello", dry_run=True, params={})
    done = _wait(lambda: mgr.get(job["id"]), lambda j: j and j["status"] == jm.SUCCEEDED)
    assert done["result"] == {"ok": True, "kind": "db", "rows": 2}
    assert done["progress"]["done"] == 2
    # 落盘
    assert (tmp_path / "ingest" / "jobs" / f"{job['id']}.json").exists()


def test_manager_queue_full(monkeypatch) -> None:
    mgr = jm.get_manager()
    mgr._ensure_worker = lambda: None  # 不启工作线程，保持队列满
    mgr.submit("db", "a.xlsx", b"x", dry_run=True, params={})
    with pytest.raises(jm.JobQueueFull):
        mgr.submit("db", "b.xlsx", b"y", dry_run=True, params={})


def test_manager_recover_marks_interrupted(tmp_path) -> None:
    jobs = tmp_path / "ingest" / "jobs"
    jobs.mkdir(parents=True)
    (jobs / "abc.json").write_text(json.dumps({
        "id": "abc", "status": "running", "kind": "db", "created_at": "x"}), encoding="utf-8")
    jm.reset_manager()
    job = jm.get_manager().get("abc")
    assert job is not None and job["status"] == jm.INTERRUPTED


# ── HTTP 契约 ──
def make_client(settings_factory, **extra):
    return TestClient(create_app(settings_factory(**extra)))


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def test_api_create_and_poll(settings_factory, monkeypatch) -> None:
    monkeypatch.setattr(jm, "_execute_job", _fake_exec)
    client = make_client(settings_factory, INGEST_WEB_ENABLED="true")
    r = client.post("/api/system/ingest/jobs", json={
        "kind": "db", "filename": "a.xlsx", "content_base64": _b64(b"hi"),
        "dry_run": True})
    assert r.status_code == 200 and r.json()["id"]
    jid = r.json()["id"]
    deadline = time.time() + 5
    body = None
    while time.time() < deadline:
        body = client.get(f"/api/system/ingest/jobs/{jid}").json()
        if body["status"] in (jm.SUCCEEDED, jm.FAILED):
            break
        time.sleep(0.02)
    assert body["status"] == jm.SUCCEEDED
    assert "upload_path" not in body  # 不外泄服务器路径
    assert client.get("/api/system/ingest/jobs").json()["jobs"]


def test_api_disabled_returns_404(settings_factory) -> None:
    client = make_client(settings_factory, INGEST_WEB_ENABLED="false")
    assert client.get("/api/system/ingest/jobs").status_code == 404
    r = client.post("/api/system/ingest/jobs", json={
        "kind": "db", "filename": "a.xlsx", "content_base64": _b64(b"x")})
    assert r.status_code == 404


def test_api_bad_ext_and_base64(settings_factory) -> None:
    client = make_client(settings_factory, INGEST_WEB_ENABLED="true")
    assert client.post("/api/system/ingest/jobs", json={
        "kind": "db", "filename": "a.csv", "content_base64": _b64(b"x")}).status_code == 400
    assert client.post("/api/system/ingest/jobs", json={
        "kind": "db", "filename": "a.xlsx", "content_base64": "!!!notbase64!!!"}).status_code == 400


def test_api_oversize(settings_factory) -> None:
    client = make_client(settings_factory, INGEST_WEB_ENABLED="true",
                         INGEST_MAX_UPLOAD_MB="1")
    big = b"0" * (1024 * 1024 + 10)  # > 1MB
    r = client.post("/api/system/ingest/jobs", json={
        "kind": "knowledge", "filename": "a.xlsx", "content_base64": _b64(big)})
    assert r.status_code == 413


def test_api_admin_gate(settings_factory) -> None:
    client = make_client(settings_factory, INGEST_WEB_ENABLED="true", USERS_ENABLED="true")
    r = client.get("/api/system/ingest/jobs")
    assert r.status_code in (401, 403)
    assert r.json()["error_code"] in (4011, 4031)
