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


def test_manager_queue_full_cleans_orphan_upload(monkeypatch, tmp_path) -> None:
    """P3：队列满=不排队，刚建的上传目录/状态文件不能留成孤儿。"""
    mgr = jm.get_manager()
    mgr._ensure_worker = lambda: None
    first = mgr.submit("db", "a.xlsx", b"x", dry_run=True, params={})
    with pytest.raises(jm.JobQueueFull):
        mgr.submit("db", "b.xlsx", b"y", dry_run=True, params={})
    ups = tmp_path / "ingest" / "uploads"
    assert {p.name for p in ups.iterdir()} == {first["id"]}
    assert len(list((tmp_path / "ingest" / "jobs").glob("*.json"))) == 1


def test_manager_memory_cap_keeps_recent(monkeypatch, tmp_path) -> None:
    """P3：内存只保留最近 N 条终态作业；磁盘状态不删。"""
    monkeypatch.setenv("BIDQA_INGEST_MAX_JOBS", "2")
    monkeypatch.setattr(jm, "_execute_job", _fake_exec)
    mgr = jm.get_manager()
    ids = []
    for name in ("a.xlsx", "b.xlsx", "c.xlsx"):
        job = mgr.submit("db", name, b"x", dry_run=True, params={})
        ids.append(job["id"])
        _wait(lambda jid=job["id"]: mgr.get(jid),
              lambda j: j and j["status"] == jm.SUCCEEDED)
    assert len(mgr._jobs) == 2
    assert mgr.get(ids[0]) is None
    assert mgr.get(ids[2]) is not None
    assert (tmp_path / "ingest" / "jobs" / f"{ids[0]}.json").exists()


def test_manager_recover_respects_memory_cap(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("BIDQA_INGEST_MAX_JOBS", "2")
    jobs = tmp_path / "ingest" / "jobs"
    jobs.mkdir(parents=True)
    for i, created in enumerate(("2026-01-01", "2026-01-02", "2026-01-03")):
        (jobs / f"j{i}.json").write_text(json.dumps({
            "id": f"j{i}", "status": "succeeded", "kind": "db",
            "created_at": created}), encoding="utf-8")
    jm.reset_manager()
    mgr = jm.get_manager()
    assert mgr.get("j0") is None
    assert mgr.get("j1") is not None and mgr.get("j2") is not None
    assert (jobs / "j0.json").exists()


def test_manager_recover_marks_interrupted(tmp_path) -> None:
    jobs = tmp_path / "ingest" / "jobs"
    jobs.mkdir(parents=True)
    (jobs / "abc.json").write_text(json.dumps({
        "id": "abc", "status": "running", "kind": "db", "created_at": "x"}), encoding="utf-8")
    jm.reset_manager()
    job = jm.get_manager().get("abc")
    assert job is not None and job["status"] == jm.INTERRUPTED


def test_manager_survives_persist_failure(monkeypatch) -> None:
    """P1-1：一次落盘失败不得杀死唯一 worker；下一作业仍能跑完。"""
    monkeypatch.setattr(jm, "_execute_job", _fake_exec)
    mgr = jm.get_manager()
    real_persist = mgr._persist

    def flaky_persist(job):
        if job.get("status") == jm.SUCCEEDED:
            raise OSError("disk full")  # 模拟 finally 落盘失败
        return real_persist(job)

    monkeypatch.setattr(mgr, "_persist", flaky_persist)
    first = mgr.submit("db", "a.xlsx", b"x", dry_run=True, params={})
    _wait(lambda: mgr.get(first["id"]),
          lambda j: j and j["status"] in (jm.SUCCEEDED, jm.FAILED))
    second = mgr.submit("db", "b.xlsx", b"y", dry_run=True, params={})
    done = _wait(lambda: mgr.get(second["id"]),
                 lambda j: j and j["status"] == jm.SUCCEEDED)
    assert done["result"]["ok"] is True


def test_mapping_base64_not_persisted_or_public(monkeypatch, tmp_path) -> None:
    """P1-2：mapping_base64 只留在内存执行；落盘/对外视图不得携带。"""
    monkeypatch.setattr(jm, "_execute_job", _fake_exec)
    mgr = jm.get_manager()
    big = _b64(b"x" * 1024)
    job = mgr.submit("graph", "graph", b"", dry_run=True,
                     params={"mapping_base64": big})
    assert job["params"]["mapping_base64"] == big  # 内存执行仍需可用
    _wait(lambda: mgr.get(job["id"]), lambda j: j and j["status"] == jm.SUCCEEDED)
    saved = (tmp_path / "ingest" / "jobs" / f"{job['id']}.json").read_text(encoding="utf-8")
    data = json.loads(saved)
    assert "mapping_base64" not in data["params"]
    assert big not in saved


def test_get_returns_snapshot_not_live_reference(monkeypatch) -> None:
    """P2-5：get()/list_jobs() 返回快照，调用方改写不污染内部作业状态。"""
    monkeypatch.setattr(jm, "_execute_job", _fake_exec)
    mgr = jm.get_manager()
    job = mgr.submit("db", "a.xlsx", b"x", dry_run=True, params={})
    snap = mgr.get(job["id"])
    assert snap is not None
    snap["status"] = "hacked"
    snap["progress"]["phase"] = "hacked"
    snap["artifacts"].append("hacked")
    again = mgr.get(job["id"])
    assert again is not None
    assert again["status"] != "hacked"
    assert again["progress"]["phase"] != "hacked"
    assert "hacked" not in again["artifacts"]
    listed = mgr.list_jobs()
    assert listed and all(j["status"] != "hacked" for j in listed)
    _wait(lambda: mgr.get(job["id"]), lambda j: j and j["status"] in (jm.SUCCEEDED, jm.FAILED))


def test_mapping_from_job_rejects_traversal() -> None:
    """P2-9：mapping_from_job 只接受 12 位小写 hex，路径不得逃出 uploads 根。"""
    assert jm._artifact_mapping_path("../../etc/passwd") is None
    assert jm._artifact_mapping_path("..%2f..%2fetc") is None
    assert jm._artifact_mapping_path("a" * 12) is None  # 合法形状但产物不存在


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


def test_api_pdf_ext_validation(settings_factory, monkeypatch) -> None:
    monkeypatch.setattr(jm, "_execute_job", _fake_exec)
    client = make_client(settings_factory, INGEST_WEB_ENABLED="true")
    ok = client.post("/api/system/ingest/jobs", json={
        "kind": "pdf", "filename": "法规.pdf", "content_base64": _b64(b"%PDF-1.4 fake"),
        "dry_run": True})
    assert ok.status_code == 200
    bad = client.post("/api/system/ingest/jobs", json={
        "kind": "pdf", "filename": "a.xlsx", "content_base64": _b64(b"x"), "dry_run": True})
    assert bad.status_code == 400


def test_api_mapping_base64_not_in_response(settings_factory, monkeypatch) -> None:
    """P1-2：列表/详情不返回 mapping_base64（避免 MB 级响应）。"""
    monkeypatch.setattr(jm, "_execute_job", _fake_exec)
    client = make_client(settings_factory, INGEST_WEB_ENABLED="true")
    mapping = _b64(b'{"winner": []}')
    r = client.post("/api/system/ingest/jobs", json={
        "kind": "graph", "dry_run": True, "mapping_base64": mapping})
    assert r.status_code == 200
    jid = r.json()["id"]
    detail = client.get(f"/api/system/ingest/jobs/{jid}").json()
    assert "mapping_base64" not in detail["params"]
    listed = client.get("/api/system/ingest/jobs").json()["jobs"]
    assert all("mapping_base64" not in (j.get("params") or {}) for j in listed)


def test_api_mapping_base64_oversize(settings_factory) -> None:
    client = make_client(settings_factory, INGEST_WEB_ENABLED="true",
                         INGEST_MAX_UPLOAD_MB="1")
    r = client.post("/api/system/ingest/jobs", json={
        "kind": "graph", "dry_run": True, "mapping_base64": "A" * (1024 * 1024 * 2)})
    assert r.status_code == 413


def test_api_graph_needs_no_file(settings_factory, monkeypatch) -> None:
    monkeypatch.setattr(jm, "_execute_job", _fake_exec)
    client = make_client(settings_factory, INGEST_WEB_ENABLED="true")
    r = client.post("/api/system/ingest/jobs", json={"kind": "graph", "dry_run": True})
    assert r.status_code == 200 and r.json()["id"]
    # P2d：归一已支持（创建阶段不再拒绝）
    n = client.post("/api/system/ingest/jobs",
                    json={"kind": "graph", "dry_run": True, "normalize": True})
    assert n.status_code == 200 and n.json()["id"]


def test_graph_clear_gate_requires_confirm() -> None:
    """清空重建必须确认（在连库/写库前失败，不碰真实 Neo4j）。"""
    mgr = jm.get_manager()
    j1 = mgr.submit("graph", "graph", b"", dry_run=True,
                    params={"clear": True, "confirm_destructive": False})
    d1 = _wait(lambda: mgr.get(j1["id"]),
               lambda j: j and j["status"] in (jm.SUCCEEDED, jm.FAILED))
    assert d1["status"] == jm.FAILED and "confirm_destructive" in d1["error"]


def test_job_log_and_sse_events(settings_factory, monkeypatch) -> None:
    monkeypatch.setattr(jm, "_execute_job", _fake_exec)
    client = make_client(settings_factory, INGEST_WEB_ENABLED="true")
    r = client.post("/api/system/ingest/jobs", json={
        "kind": "db", "filename": "a.xlsx", "content_base64": _b64(b"x"), "dry_run": True})
    jid = r.json()["id"]
    deadline = time.time() + 5
    while time.time() < deadline:
        if client.get(f"/api/system/ingest/jobs/{jid}").json()["status"] == jm.SUCCEEDED:
            break
        time.sleep(0.02)
    log_text = jm.get_manager().log_path(jid).read_text(encoding="utf-8")
    assert "job started" in log_text and "job succeeded" in log_text

    resp = client.get(f"/api/system/ingest/jobs/{jid}/events")
    assert resp.status_code == 200
    assert "text/event-stream" in resp.headers["content-type"]
    assert '"type": "log"' in resp.text and '"type": "done"' in resp.text


def test_audit_jsonl_records_operator_and_events(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(jm, "_execute_job", _fake_exec)
    mgr = jm.get_manager()
    job = mgr.submit("db", "a.xlsx", b"x", dry_run=True, params={}, operator="alice")
    _wait(lambda: mgr.get(job["id"]), lambda j: j and j["status"] == jm.SUCCEEDED)
    lines = (tmp_path / "ingest" / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    events = [json.loads(line) for line in lines]
    names = [e["event"] for e in events if e["id"] == job["id"]]
    assert names[0] == "created" and "started" in names and "succeeded" in names
    assert all(e["operator"] == "alice" for e in events if e["id"] == job["id"])


def test_api_audit_report_and_csv(settings_factory, monkeypatch) -> None:
    monkeypatch.setattr(jm, "_execute_job", _fake_exec)
    client = make_client(settings_factory, INGEST_WEB_ENABLED="true")
    r = client.post("/api/system/ingest/jobs", json={
        "kind": "db", "filename": "a.xlsx", "content_base64": _b64(b"hi"), "dry_run": True})
    jid = r.json()["id"]
    deadline = time.time() + 5
    while time.time() < deadline:
        if client.get(f"/api/system/ingest/jobs/{jid}").json()["status"] == jm.SUCCEEDED:
            break
        time.sleep(0.02)
    body = client.get("/api/system/ingest/audit").json()
    assert any(row["id"] == jid and row["status"] == "succeeded" for row in body["rows"])
    csv_resp = client.get("/api/system/ingest/audit", params={"format": "csv"})
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]
    assert "operator" in csv_resp.text and jid in csv_resp.text


def test_estimate_normalize_pure() -> None:
    from bidqa.ingest.graph_build import estimate_normalize

    entities = {"winner": [f"w{i}" for i in range(120)],
                "purchaser": ["p1"], "agency": []}
    est = estimate_normalize(entities)
    assert est["fields"]["winner"]["batches"] == 3   # 120 / 50
    assert est["fields"]["purchaser"]["batches"] == 0  # <2 名不切批
    assert est["tokens_total"] > 0


def test_graph_mapping_upload_invalid_and_missing() -> None:
    """非法上传映射 / 找不到预览映射 → 在连库前失败（不碰真实 Neo4j）。"""
    mgr = jm.get_manager()
    bad = mgr.submit("graph", "graph", b"", dry_run=True,
                     params={"mapping_base64": _b64(b"not json")})
    d1 = _wait(lambda: mgr.get(bad["id"]),
               lambda j: j and j["status"] in (jm.SUCCEEDED, jm.FAILED))
    assert d1["status"] == jm.FAILED and "映射文件" in d1["error"]

    miss = mgr.submit("graph", "graph", b"", dry_run=True,
                      params={"mapping_from_job": "deadbeef"})
    d2 = _wait(lambda: mgr.get(miss["id"]),
               lambda j: j and j["status"] in (jm.SUCCEEDED, jm.FAILED))
    assert d2["status"] == jm.FAILED and "找不到" in d2["error"]


def test_pdf_summarize_estimate_and_gate() -> None:
    """P2b：dry-run 返回 token 预估；真跑未带 accept_estimate=true → 失败且不调模型/不写库。"""
    mgr = jm.get_manager()
    text = "第一条 本规定适用于空调采购。\n第二条 采购人应当公开发布公告。\n".encode("utf-8")
    job = mgr.submit("pdf", "法规.txt", text, dry_run=True, params={"summarize": True})
    done = _wait(lambda: mgr.get(job["id"]), lambda j: j and j["status"] in (jm.SUCCEEDED, jm.FAILED))
    assert done["status"] == jm.SUCCEEDED
    est = done["result"]["estimate"]
    assert est and est["blocks"] >= 1 and est["tokens_total"] > 0

    blocked = mgr.submit("pdf", "法规.txt", text, dry_run=False,
                         params={"summarize": True, "accept_estimate": False})
    failed = _wait(lambda: mgr.get(blocked["id"]),
                   lambda j: j and j["status"] in (jm.SUCCEEDED, jm.FAILED))
    assert failed["status"] == jm.FAILED
    assert "accept_estimate" in failed["error"]


def test_pdf_txt_dry_run_real_pipeline() -> None:
    """P2a 真跑：.txt → parse_txt → split → dry-run（不写嵌入/不写库）。"""
    mgr = jm.get_manager()
    text = "第一条 本规定适用于空调采购。\n第二条 采购人应当公开发布公告。\n".encode("utf-8")
    job = mgr.submit("pdf", "法规.txt", text, dry_run=True,
                     params={"title": "测试法规", "source_type": "法规"})
    done = _wait(lambda: mgr.get(job["id"]), lambda j: j and j["status"] in (jm.SUCCEEDED, jm.FAILED))
    assert done["status"] == jm.SUCCEEDED, done.get("error")
    assert done["result"]["dry_run"] is True
    assert done["result"]["engine"] == "txt"
    assert done["result"]["chunks"] >= 1
