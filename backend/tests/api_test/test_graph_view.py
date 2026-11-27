"""A17 图谱关系视图契约：邻域图形状 / 边类型 / 诚实降级 / 缓存。

用 FakeNeo 钉 Cypher 分派，真实图谱数值由 db_test 集成覆盖（服务在线时）。
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

import bidqa.api.graph as graph_api
import bidqa.application.graph_view as view
from bidqa.main import create_app


class FakeNeo:
    """按 Cypher 关键字分派：stats / suppliers / purchasers / top subjects。"""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def execute(self, cypher: str, **params: Any) -> list[dict[str, Any]]:
        self.calls.append(" ".join(cypher.split()))
        if "count(p) AS projects, coalesce(sum(p.amount), 0) AS amount" in cypher \
                and "$limit" in cypher:
            return [{"label": "空调", "projects": 180, "amount": 9_000_000},
                    {"label": "硒鼓", "projects": 170, "amount": 5_000_000}]
        if "purchaser" in cypher.lower() and "PROCURED" in cypher:
            return [{"label": "舒城县公安局", "weight": 4, "amount": 120_000}]
        if "Supplier" in cypher:
            return [{"label": "旌德县同心家电有限责任公司", "weight": 4, "amount": 80_000},
                    {"label": "枞阳县鸿峰建材店", "weight": 3, "amount": 60_000}]
        return [{"projects": 180, "amount": 9_000_000}]


@pytest.fixture(autouse=True)
def _clear_cache():
    graph_api._cache.clear()
    yield
    graph_api._cache.clear()


def test_neighborhood_builds_nodes_and_edges(monkeypatch) -> None:
    neo = FakeNeo()
    monkeypatch.setattr(view, "build_neo", lambda: neo)
    data = view.neighborhood("空调", suppliers=25, purchasers=12)

    kinds = [n["type"] for n in data["nodes"]]
    assert kinds.count("subject") == 1 and kinds.count("supplier") == 2
    assert kinds.count("purchaser") == 1
    center = next(n for n in data["nodes"] if n["type"] == "subject")
    assert center["id"] == "sm:空调" and center["weight"] == 180
    assert {e["type"] for e in data["edges"]} == {"WON", "PROCURED"}
    # 边两端必须都能在 nodes 里找到（前端直接按 id 建边）
    ids = {n["id"] for n in data["nodes"]}
    assert all(e["source"] in ids and e["target"] in ids for e in data["edges"])
    assert data["stats"] == {"projects": 180, "amount": 9_000_000,
                             "suppliers": 2, "purchasers": 1, "truncated": False}


def test_neighborhood_degrades_when_neo_missing(monkeypatch) -> None:
    monkeypatch.setattr(view, "build_neo", lambda: None)
    assert view.neighborhood("空调") == {"status": "不可用"}
    assert view.top_subjects() == {"status": "不可用"}


def test_endpoints_shape_and_cache(settings_factory, monkeypatch) -> None:
    calls = {"n": 0}

    def fake_nb(subject: str, *, suppliers: int = 25, purchasers: int = 12) -> dict[str, Any]:
        calls["n"] += 1
        return {"subject": subject, "nodes": [], "edges": [], "stats": {}}

    monkeypatch.setattr(view, "neighborhood", fake_nb)
    monkeypatch.setattr(view, "top_subjects", lambda limit=20: {"subjects": []})
    client = TestClient(create_app(settings_factory()))

    r = client.get("/api/graph/subjects")
    assert r.status_code == 200 and r.json() == {"subjects": []}

    r2 = client.get("/api/graph/neighborhood", params={"subject": "空调"})
    assert r2.status_code == 200 and r2.json()["subject"] == "空调"
    assert client.get("/api/graph/neighborhood",
                      params={"subject": "空调"}).json() == r2.json()
    assert calls["n"] == 1  # 第二次命中 30s 缓存

    # 空 subject 被参数校验挡下（本项目统一 400/4001，见 error_handlers）
    bad = client.get("/api/graph/neighborhood", params={"subject": ""})
    assert bad.status_code == 400
