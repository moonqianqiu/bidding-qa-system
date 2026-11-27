"""数据看板聚合用例（A16）：业务库单端点出 KPI + 日趋势 + 四类 Top10 + 反馈分布。

口径（docs/01 §3.1 A16）：
- 金额单位=元；`sum/avg` 用 `::bigint` 收口（Decimal 不进 JSON）；
- 排名一律「按中标金额降序、同额再看项目数」，同时带 `projects` 供前端显示量级；
- 日期取 `publish_date`（本库唯一有跨天分布的业务日期列；`change_date/plan_date` 全空）；
- 全表只读 SELECT，无写入（AGENTS 硬约束：看板不得反写业务库）。

诚实降级（跨层硬约束 1）：PG 不可用 → 整节 `{"status": "不可用"}`，绝不记 0；
30s 缓存属端点层（api/dashboard），不在这里。
"""

from __future__ import annotations

from typing import Any

from bidqa.database.factory import build_pg

_UNAVAILABLE = {"status": "不可用"}  # 硬约束 1：取不到记「不可用」，绝不记 0

TOP_N = 10

# 排名维度白名单（列名拼进 SQL 前必须来自这里，禁止外部传入）
# 第三项=排序口径：地区/标的物按**项目数**（金额会被个别超大项目带偏），
# 采购人/供应商按**中标金额**（看体量）；两组都同时带 projects/amount 供前端显示
_RANK_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("region", "region", "projects"),
    ("subject", "subject_matter", "projects"),
    ("purchaser", "purchaser", "amount"),
    ("supplier", "winner", "amount"),
)


def _kpi(conn: Any) -> dict[str, Any]:
    row = conn.execute(
        "SELECT count(*) AS projects,"
        " coalesce(sum(award_amount), 0)::bigint AS amount_total,"
        " coalesce(avg(award_amount), 0)::bigint AS amount_avg,"
        " count(DISTINCT region) AS regions,"
        " count(DISTINCT subject_matter) AS subjects,"
        " count(DISTINCT purchaser) AS purchasers,"
        " count(DISTINCT winner) AS suppliers"
        " FROM bidding_procurement").fetchone()
    return dict(row)


def _daily(conn: Any) -> list[dict[str, Any]]:
    """按发布日趋势（本库跨 2023-10-09~10-20 共 12 天；按月只有一个桶故按天）。"""
    rows = conn.execute(
        "SELECT to_char(publish_date, 'YYYY-MM-DD') AS label,"
        " count(*) AS projects,"
        " coalesce(sum(award_amount), 0)::bigint AS amount"
        " FROM bidding_procurement WHERE publish_date IS NOT NULL"
        " GROUP BY 1 ORDER BY 1").fetchall()
    return [dict(r) for r in rows]


def _top(conn: Any, column: str, order_by: str) -> list[dict[str, Any]]:
    order = "projects DESC, amount DESC" if order_by == "projects" else "amount DESC, projects DESC"
    rows = conn.execute(
        f"SELECT {column} AS label, count(*) AS projects,"
        f" coalesce(sum(award_amount), 0)::bigint AS amount"
        f" FROM bidding_procurement"
        f" WHERE {column} IS NOT NULL AND {column} <> ''"
        f" GROUP BY 1 ORDER BY {order} LIMIT {TOP_N}").fetchall()
    return [dict(r) for r in rows]


def _feedback(conn: Any) -> dict[str, Any]:
    """点踩/点赞分布（A7 反馈表；无行=0 是真实值，不是「不可用」）。"""
    out: dict[str, Any] = {"up": 0, "down": 0}
    rows = conn.execute("SELECT rating, count(*) AS n FROM feedback GROUP BY 1").fetchall()
    for r in rows:
        key = "up" if str(r["rating"]) == "up" else "down"
        out[key] = int(r["n"])
    return out


def collect() -> dict[str, Any]:
    """看板数据面：kpi / daily / top{region,subject,purchaser,supplier} / feedback。"""
    try:
        pg = build_pg()
        if pg is None:
            raise RuntimeError("未配置或不可用")
        conn = pg.connection()
        return {
            "kpi": _kpi(conn),
            "daily": _daily(conn),
            "top": {key: _top(conn, column, order) for key, column, order in _RANK_COLUMNS},
            "feedback": _feedback(conn),
        }
    except Exception:
        return dict(_UNAVAILABLE)
