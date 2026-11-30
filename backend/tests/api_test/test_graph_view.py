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


class FakeNeoGeneral:
    """三中心通用：按 Cypher 特征分派（top 榜 / stats / 邻居组）。"""

    def execute(self, cypher: str, **params: Any) -> list[dict[str, Any]]:
        c = " ".join(cypher.split())
        if "$limit" in c and "AS projects" in c:  # top_entities 榜
            return [{"label": "X", "projects": 3, "amount": 300}]
        if "$limit" in c and "AS weight" in c:  # 邻居组
            if "SubjectMatter" in c:
                return [{"label": "标的一", "weight": 2, "amount": 200}]
            if "Supplier" in c:
                return [{"label": "供一", "weight": 2, "amount": 200}]
            if "Purchaser" in c:
                return [{"label": "采一", "weight": 2, "amount": 200}]
        return [{"projects": 4, "amount": 400}]  # stats


def test_top_entities_by_kind(monkeypatch) -> None:
    monkeypatch.setattr(view, "build_neo", lambda: FakeNeoGeneral())
    for kind in ("subject", "supplier", "purchaser"):
        r = view.top_entities(kind, limit=5)
        assert r["kind"] == kind and r["entities"][0]["label"] == "X"
    with pytest.raises(ValueError):
        view.top_entities("bogus")


def test_neighborhood_general_three_centers(monkeypatch) -> None:
    monkeypatch.setattr(view, "build_neo", lambda: FakeNeoGeneral())
    # 供应商为中心 → 邻居含 标的物(subject) + 采购人(purchaser)
    r = view.neighborhood_general("supplier", "供一", limit=25)
    assert r["center"] == {"kind": "supplier", "name": "供一"}
    types = [n["type"] for n in r["nodes"]]
    assert types.count("supplier") == 1 and "subject" in types and "purchaser" in types
    ids = {n["id"] for n in r["nodes"]}
    assert all(e["source"] in ids and e["target"] in ids for e in r["edges"])
    assert set(r["stats"]["counts"]) == {"subject", "purchaser"}

    # 采购人为中心 → 邻居含 标的物(subject) + 供应商(supplier)
    r2 = view.neighborhood_general("purchaser", "采一", limit=25)
    t2 = [n["type"] for n in r2["nodes"]]
    assert "subject" in t2 and "supplier" in t2


class FakeNeoPaging:
    """邻居组按请求的 limit 返回等量行（用于验证 skip/has_more 分批语义）。"""

    def execute(self, cypher: str, **params: Any) -> list[dict[str, Any]]:
        c = " ".join(cypher.split())
        if "$limit" in c:
            n = int(params.get("limit", 0))
            skip = int(params.get("skip", 0))
            return [{"label": f"L{skip}_{i}", "weight": 1, "amount": 1} for i in range(n)]
        return [{"projects": 9, "amount": 900}]


def test_neighborhood_general_paging(monkeypatch) -> None:
    monkeypatch.setattr(view, "build_neo", lambda: FakeNeoPaging())
    r = view.neighborhood_general("subject", "x", limit=5, skip=10)
    # 每组请求 limit+1 行 → 判断有下一页，切回 limit=5
    assert r["stats"]["counts"] == {"supplier": 5, "purchaser": 5}
    assert r["stats"]["has_more"] is True and r["stats"]["truncated"] is True
    assert r["stats"]["skip"] == 10 and r["stats"]["limit"] == 5
    assert len(r["nodes"]) == 11  # 中心 1 + 两组各 5


def test_general_degrades_without_neo(monkeypatch) -> None:
    monkeypatch.setattr(view, "build_neo", lambda: None)
    assert view.top_entities("subject") == {"status": "不可用"}
    assert view.neighborhood_general("purchaser", "x") == {"status": "不可用"}


def test_general_endpoints_shape_and_validation(settings_factory, monkeypatch) -> None:
    monkeypatch.setattr(view, "top_entities",
                        lambda kind, limit=20: {"kind": kind, "entities": []})
    monkeypatch.setattr(view, "neighborhood_general",
                        lambda kind, name, *, limit=25, skip=0: {
                            "center": {"kind": kind, "name": name},
                            "nodes": [], "edges": [], "stats": {}})
    client = TestClient(create_app(settings_factory()))

    assert client.get("/api/graph/entities", params={"kind": "supplier"}).json()["kind"] == "supplier"
    # 非法 kind 被 pattern 校验挡下（400/4001）
    assert client.get("/api/graph/entities", params={"kind": "bogus"}).status_code == 400

    r = client.get("/api/graph/neighborhood_general",
                   params={"kind": "purchaser", "name": "x"})
    assert r.status_code == 200 and r.json()["center"]["name"] == "x"
    assert client.get("/api/graph/neighborhood_general",
                      params={"kind": "purchaser", "name": ""}).status_code == 400
