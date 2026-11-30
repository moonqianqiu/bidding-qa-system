"""图谱关系视图端点（A17）：标的物邻域图 + 标的物榜。

与 `search_graph` 工具的分工：工具给**模型**看（文本/图表），本端点给**前端**画
（nodes/edges 结构）。两者共用同一 Neo4j 只读语义，不写库。

任意登录用户可读（业务数据视图，与 /api/dashboard 同口径）。
缓存 30s：图为纯展示，与 health/console 同款 TTL。
"""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Query

from bidqa.application import graph_view as view

router = APIRouter()

# 每张图一个缓存槽（subject 维度），避免为每个标的物各存一份把内存吃满
_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_TTL = 30.0
_MAX_CACHE = 32


def _cached(key: str, build: Any) -> dict[str, Any]:
    now = time.monotonic()
    hit = _cache.get(key)
    if hit and now - hit[0] < _TTL:
        return hit[1]
    data = build()
    if len(_cache) >= _MAX_CACHE:
        _cache.clear()  # 容量即上限，满即清（不做 LRU 猜测）
    _cache[key] = (now, data)
    return data


@router.get("/api/graph/subjects")
def graph_subjects(limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
    """标的物榜（按项目数降序）：图页下拉 + 首页推荐入口用。"""
    return _cached(f"subjects:{limit}", lambda: view.top_subjects(limit))


@router.get("/api/graph/neighborhood")
def graph_neighborhood(
    subject: str = Query(min_length=1, max_length=100),
    suppliers: int = Query(default=25, ge=1, le=100),
    purchasers: int = Query(default=12, ge=0, le=100),
) -> dict[str, Any]:
    """以标的物为中心的一层邻域：nodes/edges + stats（truncated=显示上限非全量）。"""
    key = f"nb:{subject}:{suppliers}:{purchasers}"
    return _cached(key, lambda: view.neighborhood(
        subject, suppliers=suppliers, purchasers=purchasers))


_KIND_RE = "^(subject|supplier|purchaser)$"


@router.get("/api/graph/entities")
def graph_entities(
    kind: str = Query(default="subject", pattern=_KIND_RE),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    """实体榜（按类型）：subject/supplier/purchaser → 图页“中心类型”下拉。"""
    return _cached(f"entities:{kind}:{limit}", lambda: view.top_entities(kind, limit))


@router.get("/api/graph/neighborhood_general")
def graph_neighborhood_general(
    kind: str = Query(default="subject", pattern=_KIND_RE),
    name: str = Query(min_length=1, max_length=100),
    limit: int = Query(default=25, ge=1, le=100),
    skip: int = Query(default=0, ge=0, le=100_000),
) -> dict[str, Any]:
    """任意类型实体的一层邻域（点击节点换中心反复钻取；skip 分批看更多邻居）。"""
    key = f"nbg:{kind}:{name}:{limit}:{skip}"
    return _cached(key, lambda: view.neighborhood_general(kind, name, limit=limit, skip=skip))
