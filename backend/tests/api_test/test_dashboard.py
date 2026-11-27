"""A16 业务数据看板契约：形状 / 排序口径 / 诚实降级 / 缓存。

分层：聚合在 application/admin/dashboard（用 FakeConn 钉 SQL 形状），
端点只测 traffic 注入 + 30s 缓存（替换 collect 缝）。
真实 PG 上的数值正确性由 db_test 的集成用例覆盖，此处不赌真实库。
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

import bidqa.api.dashboard as dash_api
import bidqa.application.admin.dashboard as dash_app
from bidqa.main import create_app


class _Cursor:
    def __init__(self, rows: list[dict[str, Any]]):
        self._rows = rows

    def fetchone(self) -> dict[str, Any]:
        return self._rows[0]

    def fetchall(self) -> list[dict[str, Any]]:
        return self._rows


class _Conn:
    """按 SQL 关键字分派假结果，并记录每条 SQL 供排序口径断言。"""

    def __init__(self) -> None:
        self.sqls: list[str] = []

    def execute(self, sql: str, params: Any = None) -> _Cursor:
        flat = " ".join(sql.split())
        self.sqls.append(flat)
        if "count(DISTINCT region)" in flat:
            return _Cursor([{"projects": 8489, "amount_total": 21323088647,
                             "amount_avg": 2511849, "regions": 40, "subjects": 2188,
                             "purchasers": 3504, "suppliers": 4001}])
        if "to_char(publish_date" in flat:
            return _Cursor([{"label": "2023-10-09", "projects": 3, "amount": 1236950}])
        if "FROM feedback" in flat:
            return _Cursor([{"rating": "down", "n": 66}])
        return _Cursor([{"label": "样例", "projects": 5, "amount": 100}])


class _Pg:
    def __init__(self, conn: _Conn):
        self._conn = conn

    def connection(self) -> _Conn:
        return self._conn


@pytest.fixture(autouse=True)
def _clear_cache():
    dash_api._cache = None
    yield
    dash_api._cache = None


def test_collect_shape_and_rank_order(monkeypatch) -> None:
    conn = _Conn()
    monkeypatch.setattr(dash_app, "build_pg", lambda: _Pg(conn))
    data = dash_app.collect()
    assert data["kpi"]["projects"] == 8489
    assert data["daily"][0]["label"] == "2023-10-09"
    assert set(data["top"]) == {"region", "subject", "purchaser", "supplier"}
    assert data["feedback"] == {"up": 0, "down": 66}
    # 排序口径：地区/标的物按项目数，采购人/供应商按金额（金额榜会被异常值带偏，故意分开）
    by_projects = [s for s in conn.sqls if "ORDER BY projects DESC" in s]
    by_amount = [s for s in conn.sqls if "ORDER BY amount DESC" in s]
    assert len(by_projects) == 2 and len(by_amount) == 2
    assert any("subject_matter" in s for s in by_projects)
    assert any("winner" in s for s in by_amount)


def test_collect_degrades_without_pg(monkeypatch) -> None:
    monkeypatch.setattr(dash_app, "build_pg", lambda: None)
    assert dash_app.collect() == {"status": "不可用"}


def test_endpoint_shape_traffic_and_cache(settings_factory, monkeypatch) -> None:
    calls = {"n": 0}

    def fake_collect() -> dict[str, Any]:
        calls["n"] += 1
        return {"kpi": {"projects": 1}, "daily": [], "top": {}, "feedback": {"up": 0, "down": 0}}

    monkeypatch.setattr(dash_app, "collect", fake_collect)
    client = TestClient(create_app(settings_factory()))
    r = client.get("/api/dashboard")
    assert r.status_code == 200
    body = r.json()
    assert body["traffic"]["sends"] >= 0
    assert "进程" in body["traffic"]["note"]  # 累计口径写清楚，不冒充「今日」
    assert body["cache"] == "30s"
    assert client.get("/api/dashboard").json() == body
    assert calls["n"] == 1  # 第二次命中缓存，未再聚合
