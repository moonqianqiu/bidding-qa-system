"""D3 明细排行榜出图口径（2026-11-27）：仅 order_by 排序时出图。

口径：排序明细=排行榜，天然可画；无序明细是检索结果不是榜单，不出图。
金额取不到的行跳过不画（AGENTS 硬约束 1：绝不记 0 假装零元项目）。
"""

from __future__ import annotations

from typing import Any

from bidqa.agent.assembly import dedup_charts
from bidqa.tools.db_tool import SearchDatabaseTool


class _StubRepo:
    def __init__(self, rows: list[dict[str, Any]]):
        self._rows = rows

    def query_bp(self, args: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
        return self._rows, '-- stub'


_ROWS = [
    {"project_no": "P1", "project_name": "甲项目", "winner": "A 公司",
     "award_amount": 2_000_000, "region": "安徽省合肥市", "publish_date": "2023-05-01"},
    {"project_no": "P2", "project_name": "乙项目", "winner": "B 公司",
     "award_amount": None, "region": "安徽省芜湖市", "publish_date": "2023-06-01"},
    {"project_no": "P3", "project_name": "丙项目" * 10, "winner": "C 公司",
     "award_amount": 500_000, "region": "安徽省蚌埠市", "publish_date": "2023-07-01"},
]


def test_detail_search_without_order_by_has_no_chart() -> None:
    """无序明细：只给文本与来源，不出图。"""
    tool = SearchDatabaseTool(_StubRepo(_ROWS))
    out = tool.run(tool.args_model.model_validate(
        {"query_type": "detail_search", "keyword": "项目", "top_n": 3}))
    assert out["empty"] is False
    assert out["charts"] == []
    assert len(out["sources"]) == 3


def test_detail_search_with_order_by_charts_award_amount() -> None:
    """排序明细：一张 bar 图，items.value = 中标金额（元）。"""
    tool = SearchDatabaseTool(_StubRepo(_ROWS))
    out = tool.run(tool.args_model.model_validate(
        {"query_type": "detail_search", "keyword": "项目", "top_n": 3,
         "order_by": "amount_desc"}))
    charts = out["charts"]
    assert len(charts) == 1
    chart = charts[0]
    assert chart["kind"] == "bar" and chart["source"] == "db"
    # 金额为空的行跳过：2 行有值、1 行不画（不是画成 0）
    assert [it["value"] for it in chart["items"]] == [2_000_000, 500_000]
    # 长项目名截断成 label（完整名称仍在 sources.text 里）
    assert chart["items"][1]["label"].endswith("…")
    assert "丙项目" in out["sources"][2]["text"]


def test_detail_search_all_amounts_null_chart_dropped_by_assembly() -> None:
    """全行金额取不到 → 空 items → B7 收口整张不收（无数据不出图）。"""
    rows = [{"project_no": "P9", "project_name": "无金额项目", "winner": "",
             "award_amount": None, "region": "", "publish_date": None}]
    tool = SearchDatabaseTool(_StubRepo(rows))
    out = tool.run(tool.args_model.model_validate(
        {"query_type": "detail_search", "keyword": "项目", "order_by": "amount_desc"}))
    assert out["charts"][0]["items"] == []
    assert dedup_charts(out["charts"]) == []
