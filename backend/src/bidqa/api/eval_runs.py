"""G5 评测快照 API（docs/01 §3.1）：GET /api/eval/runs[/{name}]。

离线快照是历史产物，**不随 ONLINE_EVAL_ENABLED 关闭而 404**（P2-16 契约收口，
空目录=空列表）；在线评测的实时统计在 /api/system/metrics 的 online_eval 节，
由旗标门控。快照目录 eval/results/。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from bidqa.config import Settings, get_settings
from bidqa.errors import EC_NOT_FOUND, error_body

router = APIRouter()


def _results_dir() -> Path:
    # 绝对锚定（P1-20/P1-33）：相对 CWD 曾随启动目录分家（API 与 CLI 各看各的快照）
    return Path(__file__).resolve().parents[3] / "eval" / "results"


def _404() -> JSONResponse:
    return JSONResponse(status_code=404, content=error_body(EC_NOT_FOUND, "资源不存在"))


@router.get("/api/eval/runs")
def list_runs(
    limit: int = Query(default=20, ge=1, le=500),
    kind: str | None = Query(default=None),
    settings: Settings = Depends(get_settings),
) -> Any:
    # 直接函数调用（契约测试）时，FastAPI 的 Query 默认值不会被解析为 int/None——
    # 会拿到 Query 对象（truthy），导致 kind 过滤把所有快照都排除。这里显式归一。
    if not isinstance(limit, int):
        limit = 20
    if not isinstance(kind, str):
        kind = None
    # 按**修改时间**倒序。曾经是「文件名排序取末 20」——`agent_*` 恒排在
    # `retrieval_*` 之前，快照一多就被挤出列表，页面上永远看不到 Agent 跑批
    # （2026-11-28 实测：42/42 那条不在列表里）。mtime = 最近一次评测，语义更对。
    # 2026-11-30：加 `?limit=`/`?kind=`（前端两轨仪表盘要按轨取全历史，默认仍 20 条）；
    # 每行附带轻量 `summary`，前端总览/趋势/列表无需逐条拉详情（详情仍走 /{name}）。
    files = sorted(_results_dir().glob("*.json"),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    runs: list[dict[str, Any]] = []
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        run_kind = data.get("kind", "")
        if kind and run_kind != kind:
            continue
        summary = data.get("summary", {})
        score = summary.get("avg_score")  # P2-15：avg_score=0（真零分）不被 or 链回退吞掉
        if score is None:
            score = summary.get("tool_selection_accuracy")
        runs.append({
            "name": path.name,
            "kind": run_kind,
            "total": summary.get("total"),
            "score": score,
            "hit_cap_rate": summary.get("hit_cap_rate"),
            "link": (data.get("env") or {}).get("link", ""),
            "summary": summary,  # 轻量指标（总览/趋势/列表用）；完整 cases 走 /{name}
        })
        if len(runs) >= limit:
            break
    return {"runs": runs}  # 顺序=最近在前；条数上限=limit（默认 20）


@router.get("/api/eval/runs/{name}")
def get_run(name: str, settings: Settings = Depends(get_settings)) -> Any:
    if "/" in name or ".." in name or not name.endswith(".json"):
        return _404()  # 非法标识一律 4041
    path = _results_dir() / name
    if not path.is_file():
        return _404()
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return _404()
