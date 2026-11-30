"""图谱关系视图用例（A17）：按标的物取「供应商—采购人」邻域 + 标的物榜。

只读：全部 MATCH/RETURN，无写入（AGENTS 红线：不往 Neo4j 写数据）。
诚实降级（跨层硬约束 1）：Neo4j 未配置/不可用 → `{"status": "不可用"}`，绝不返回空图冒充「没有关系」。

口径（docs/01 §3.1 A17）：
- 中心节点 = 标的物；一层 = 中标供应商（`WON` 经 Project 两跳）与采购人（`PROCURED` 两跳）；
- 边的 `weight` = 该供应商/采购人在此标的物下涉及的项目数，节点 `amount` = 中标金额合计（元）；
- 排序取 `weight` 降序；节点数由入参 `suppliers/purchasers` 截断（默认 25/12），
  截断是**显示上限**不是全量——`stats.truncated` 如实标注。
"""

from __future__ import annotations

from typing import Any

from bidqa.database.factory import build_neo

_UNAVAILABLE = {"status": "不可用"}  # 硬约束 1：取不到记「不可用」，绝不记 0

_SUPPLIERS_CYPHER = """
MATCH (s:Supplier)-[:WON]->(p:Project)-[:FOR]->(sm:SubjectMatter {name: $subject})
RETURN s.name AS label, count(p) AS weight, coalesce(sum(p.amount), 0) AS amount
ORDER BY weight DESC, amount DESC
LIMIT $limit
"""

_PURCHASERS_CYPHER = """
MATCH (pu:Purchaser)-[:PROCURED]->(p:Project)-[:FOR]->(sm:SubjectMatter {name: $subject})
RETURN pu.name AS label, count(p) AS weight, coalesce(sum(p.amount), 0) AS amount
ORDER BY weight DESC, amount DESC
LIMIT $limit
"""

_SUBJECT_STATS_CYPHER = """
MATCH (p:Project)-[:FOR]->(sm:SubjectMatter {name: $subject})
RETURN count(p) AS projects, coalesce(sum(p.amount), 0) AS amount
"""

_TOP_SUBJECTS_CYPHER = """
MATCH (p:Project)-[:FOR]->(sm:SubjectMatter)
RETURN sm.name AS label, count(p) AS projects, coalesce(sum(p.amount), 0) AS amount
ORDER BY projects DESC, amount DESC
LIMIT $limit
"""

# ── 三中心通用（2026-11-30）：标的物 / 供应商 / 采购人 都能当中心，且点击节点可换中心 ──
_TOP_SUPPLIERS_CYPHER = """
MATCH (s:Supplier)-[:WON]->(p:Project)
RETURN s.name AS label, count(p) AS projects, coalesce(sum(p.amount), 0) AS amount
ORDER BY projects DESC, amount DESC
LIMIT $limit
"""

_TOP_PURCHASERS_CYPHER = """
MATCH (pu:Purchaser)-[:PROCURED]->(p:Project)
RETURN pu.name AS label, count(p) AS projects, coalesce(sum(p.amount), 0) AS amount
ORDER BY projects DESC, amount DESC
LIMIT $limit
"""

_SUPPLIER_STATS_CYPHER = """
MATCH (s:Supplier {name: $name})-[:WON]->(p:Project)
RETURN count(p) AS projects, coalesce(sum(p.amount), 0) AS amount
"""

_PURCHASER_STATS_CYPHER = """
MATCH (pu:Purchaser {name: $name})-[:PROCURED]->(p:Project)
RETURN count(p) AS projects, coalesce(sum(p.amount), 0) AS amount
"""

# 供应商为中心：周边标的物（经其中标项目）与采购人（这些项目的采购方）
_SUPPLIER_SUBJECTS_CYPHER = """
MATCH (s:Supplier {name: $name})-[:WON]->(p:Project)-[:FOR]->(sm:SubjectMatter)
RETURN sm.name AS label, count(p) AS weight, coalesce(sum(p.amount), 0) AS amount
ORDER BY weight DESC, amount DESC
SKIP $skip LIMIT $limit
"""
_SUPPLIER_PURCHASERS_CYPHER = """
MATCH (s:Supplier {name: $name})-[:WON]->(p:Project)<-[:PROCURED]-(pu:Purchaser)
RETURN pu.name AS label, count(p) AS weight, coalesce(sum(p.amount), 0) AS amount
ORDER BY weight DESC, amount DESC
SKIP $skip LIMIT $limit
"""

# 采购人为中心：周边标的物（其采购项目）与供应商（这些项目的中标方）
_PURCHASER_SUBJECTS_CYPHER = """
MATCH (pu:Purchaser {name: $name})-[:PROCURED]->(p:Project)-[:FOR]->(sm:SubjectMatter)
RETURN sm.name AS label, count(p) AS weight, coalesce(sum(p.amount), 0) AS amount
ORDER BY weight DESC, amount DESC
SKIP $skip LIMIT $limit
"""
_PURCHASER_SUPPLIERS_CYPHER = """
MATCH (pu:Purchaser {name: $name})-[:PROCURED]->(p:Project)<-[:WON]-(s:Supplier)
RETURN s.name AS label, count(p) AS weight, coalesce(sum(p.amount), 0) AS amount
ORDER BY weight DESC, amount DESC
SKIP $skip LIMIT $limit
"""

# 标的物中心的 $name 版本（通用接口统一用 $name；旧的 $subject 版本留给 legacy neighborhood）
_SUBJECT_STATS_NAME_CYPHER = """
MATCH (p:Project)-[:FOR]->(sm:SubjectMatter {name: $name})
RETURN count(p) AS projects, coalesce(sum(p.amount), 0) AS amount
"""
_SUBJECT_SUPPLIERS_NAME_CYPHER = """
MATCH (s:Supplier)-[:WON]->(p:Project)-[:FOR]->(sm:SubjectMatter {name: $name})
RETURN s.name AS label, count(p) AS weight, coalesce(sum(p.amount), 0) AS amount
ORDER BY weight DESC, amount DESC
SKIP $skip LIMIT $limit
"""
_SUBJECT_PURCHASERS_NAME_CYPHER = """
MATCH (pu:Purchaser)-[:PROCURED]->(p:Project)-[:FOR]->(sm:SubjectMatter {name: $name})
RETURN pu.name AS label, count(p) AS weight, coalesce(sum(p.amount), 0) AS amount
ORDER BY weight DESC, amount DESC
SKIP $skip LIMIT $limit
"""

_KINDS = ("subject", "supplier", "purchaser")
_ID_PREFIX = {"subject": "sm", "supplier": "sup", "purchaser": "pur"}


def _node(node_id: str, label: str, kind: str, weight: int, amount: int) -> dict[str, Any]:
    return {"id": node_id, "label": label, "type": kind,
            "weight": int(weight), "amount": int(amount)}


def top_subjects(limit: int = 20) -> dict[str, Any]:
    """标的物榜（图页下拉用）：按项目数降序。"""
    try:
        neo = build_neo()
        if neo is None:
            raise RuntimeError("Neo4j 未配置或不可用")
        rows = neo.execute(_TOP_SUBJECTS_CYPHER, limit=limit)
        return {"subjects": [{"label": r["label"], "projects": int(r["projects"]),
                              "amount": int(r["amount"])} for r in rows]}
    except Exception:
        return dict(_UNAVAILABLE)


def neighborhood(subject: str, *, suppliers: int = 25, purchasers: int = 12) -> dict[str, Any]:
    """以标的物为中心的邻域图：nodes/edges + 统计。空标的物/不存在 → 空图（真实结果）。"""
    try:
        neo = build_neo()
        if neo is None:
            raise RuntimeError("Neo4j 未配置或不可用")
        stats_rows = neo.execute(_SUBJECT_STATS_CYPHER, subject=subject)
        stats = stats_rows[0] if stats_rows else {"projects": 0, "amount": 0}
        sup_rows = neo.execute(_SUPPLIERS_CYPHER, subject=subject, limit=suppliers)
        pur_rows = neo.execute(_PURCHASERS_CYPHER, subject=subject, limit=purchasers)
    except Exception:
        return dict(_UNAVAILABLE)

    center_id = f"sm:{subject}"
    nodes = [_node(center_id, subject, "subject", int(stats["projects"]), int(stats["amount"]))]
    edges: list[dict[str, Any]] = []
    for row in sup_rows:
        nid = f"sup:{row['label']}"
        nodes.append(_node(nid, row["label"], "supplier", int(row["weight"]), int(row["amount"])))
        edges.append({"source": center_id, "target": nid, "type": "WON",
                      "weight": int(row["weight"])})
    for row in pur_rows:
        nid = f"pur:{row['label']}"
        nodes.append(_node(nid, row["label"], "purchaser", int(row["weight"]), int(row["amount"])))
        edges.append({"source": center_id, "target": nid, "type": "PROCURED",
                      "weight": int(row["weight"])})

    total_entities = len(sup_rows) + len(pur_rows)
    return {
        "subject": subject,
        "nodes": nodes,
        "edges": edges,
        "stats": {
            "projects": int(stats["projects"]),
            "amount": int(stats["amount"]),
            "suppliers": len(sup_rows),
            "purchasers": len(pur_rows),
            "truncated": total_entities >= suppliers + purchasers,
        },
    }


# ── 三中心通用实现（新增端点 /api/graph/entities 与 /api/graph/neighborhood_general）──
_TOP_BY_KIND = {"subject": _TOP_SUBJECTS_CYPHER,
                "supplier": _TOP_SUPPLIERS_CYPHER,
                "purchaser": _TOP_PURCHASERS_CYPHER}

_STATS_BY_KIND = {"subject": _SUBJECT_STATS_NAME_CYPHER,
                  "supplier": _SUPPLIER_STATS_CYPHER,
                  "purchaser": _PURCHASER_STATS_CYPHER}

# 各组：中心 kind -> [(邻居 type, cypher)]
_NEIGHBORS_BY_KIND = {
    "subject": [("supplier", _SUBJECT_SUPPLIERS_NAME_CYPHER),
                ("purchaser", _SUBJECT_PURCHASERS_NAME_CYPHER)],
    "supplier": [("subject", _SUPPLIER_SUBJECTS_CYPHER), ("purchaser", _SUPPLIER_PURCHASERS_CYPHER)],
    "purchaser": [("subject", _PURCHASER_SUBJECTS_CYPHER), ("supplier", _PURCHASER_SUPPLIERS_CYPHER)],
}

_EDGE_TYPE = {"supplier": "WON", "purchaser": "PROCURED", "subject": "FOR"}


def top_entities(kind: str, limit: int = 20) -> dict[str, Any]:
    """按类型取实体榜（图页“中心类型”下拉用）：subject/supplier/purchaser。"""
    if kind not in _KINDS:
        raise ValueError(f"未知 kind: {kind!r}")
    try:
        neo = build_neo()
        if neo is None:
            raise RuntimeError("Neo4j 未配置或不可用")
        rows = neo.execute(_TOP_BY_KIND[kind], limit=limit)
        return {"kind": kind,
                "entities": [{"label": r["label"], "projects": int(r["projects"]),
                              "amount": int(r["amount"])} for r in rows]}
    except Exception:
        return dict(_UNAVAILABLE)


def neighborhood_general(kind: str, name: str, *, limit: int = 25, skip: int = 0) -> dict[str, Any]:
    """以任意类型实体为中心的一层邻域（点击节点可换中心反复钻取）。

    返回 `{center:{kind,name}, nodes, edges, stats:{projects,amount,counts,truncated,has_more,skip,limit}}`；
    `counts` 只统计本批实际出现的邻居类型；`has_more`=本批任一组还有下一页（每组各取 limit 条）。
    取不到 → 「不可用」，绝不画空图冒充。
    """
    if kind not in _KINDS:
        raise ValueError(f"未知 kind: {kind!r}")
    try:
        neo = build_neo()
        if neo is None:
            raise RuntimeError("Neo4j 未配置或不可用")
        stats_rows = neo.execute(_STATS_BY_KIND[kind], name=name)
        stats = stats_rows[0] if stats_rows else {"projects": 0, "amount": 0}
        groups: list[tuple[str, list[dict[str, Any]]]] = []
        has_more = False
        for ntype, cypher in _NEIGHBORS_BY_KIND[kind]:
            # 多取 1 条判断是否还有下一页，再切回 limit
            rows = neo.execute(cypher, name=name, skip=skip, limit=limit + 1)
            if len(rows) > limit:
                has_more = True
                rows = rows[:limit]
            groups.append((ntype, rows))
    except Exception:
        return dict(_UNAVAILABLE)

    center_id = f"{_ID_PREFIX[kind]}:{name}"
    nodes = [_node(center_id, name, kind, int(stats["projects"]), int(stats["amount"]))]
    edges: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    for ntype, rows in groups:
        counts[ntype] = len(rows)
        for row in rows:
            nid = f"{_ID_PREFIX[ntype]}:{row['label']}"
            nodes.append(_node(nid, row["label"], ntype, int(row["weight"]), int(row["amount"])))
            edges.append({"source": center_id, "target": nid, "type": _EDGE_TYPE[ntype],
                          "weight": int(row["weight"])})

    return {
        "center": {"kind": kind, "name": name},
        "nodes": nodes,
        "edges": edges,
        "stats": {
            "projects": int(stats["projects"]),
            "amount": int(stats["amount"]),
            "counts": counts,
            "truncated": has_more,      # 兼容旧字段语义：是否还有更多
            "has_more": has_more,
            "skip": int(skip),
            "limit": int(limit),
        },
    }
