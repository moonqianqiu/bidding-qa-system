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
