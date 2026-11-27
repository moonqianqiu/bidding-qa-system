"""D8 check_compliance 工具契约：表格形状 / 规则初判 / 无依据不编条号 / 降级不抛。

用 FakeRetriever 钉检索返回，真实语料覆盖度由 2026-11-27 的实测结论背书
（10 类条款 8 类命中；「指定检测机构」「社保人数」库内确无禁止性条文）。
"""

from __future__ import annotations

from typing import Any

from bidqa.tools.compliance import DISCLAIMER, CheckComplianceTool


class _Hit:
    def __init__(self, hit_id: str, title: str, text: str, score: float = 0.8) -> None:
        self.id = hit_id
        self.title = title
        self.text = text
        self.score = score
        self.source_type = "法规"
        self.chapter = ""
        self.ref = ""
        self.page = None
        self.url = ""
        self.batch_id = ""

    def as_source(self) -> dict[str, Any]:
        return {"id": self.id, "source_type": self.source_type, "title": self.title,
                "text": self.text, "url": self.url, "score": self.score}


class _Result:
    def __init__(self, hits: list[_Hit], mode: str = "hybrid",
                 degraded: list[str] | None = None) -> None:
        self.hits = hits
        self.mode = mode
        self.degraded = degraded or []


class FakeRetriever:
    def __init__(self, hits: list[_Hit] | None = None, exc: Exception | None = None) -> None:
        self._hits = hits or []
        self._exc = exc
        self.queries: list[str] = []

    def retrieve(self, question: str, top_k: int = 5) -> _Result:
        self.queries.append(question)
        if self._exc:
            raise self._exc
        return _Result(self._hits[:top_k])


_LAW_HIT = _Hit("c1", "中华人民共和国政府采购法实施条例 第二十条",
                "采购人或者采购代理机构有下列情形之一的，属于以不合理的条件对供应商"
                "实行差别待遇或者歧视待遇：（七）非法限定供应商的所有制形式、组织形式或者所在地。")


def _run(text: str, **kw: Any) -> dict[str, Any]:
    tool = CheckComplianceTool(FakeRetriever([_LAW_HIT]))
    return tool.run(tool.args_model.model_validate({"text": text, **kw}))


def test_returns_markdown_table_with_verdict_ref_and_disclaimer() -> None:
    out = _run("1. 投标人须在合肥市设有分支机构")
    text = out["text"]
    assert "| # | 条款摘要 | 风险 | 依据 | 建议 |" in text  # 表头固定（前端 GFM 直接渲染）
    assert "存疑" in text
    assert "第二十条第（七）项" in text  # 规则给出应引条款
    assert DISCLAIMER in text  # 免责行必在
    assert out["charts"] == []  # 表格不走图表通道
    assert len(out["sources"]) == 1 and out["sources"][0]["id"] == "c1"


def test_no_evidence_category_never_invents_clause_number() -> None:
    """「指定检测机构」库内确无禁止性条文 → 必须标「库内无依据」，不给条号。"""
    out = _run("1. 投标人须提供指定检测机构出具的检测报告")
    text = out["text"]
    assert "库内无依据" in text
    assert "人工复核" in text
    assert "第（" not in text and "第二十条第（三）项" not in text


def test_max_clauses_truncates_and_notes_it() -> None:
    text = "\n".join(f"{i}. 条款{i}：投标人须在本地设有分支机构" for i in range(1, 6))
    out = _run(text, max_clauses=2)
    assert "已审查 2 条" in out["text"]
    assert "截断" in out["text"]


def test_retrieval_error_does_not_raise_and_marks_evidence_missing() -> None:
    tool = CheckComplianceTool(FakeRetriever(exc=RuntimeError("qdrant down")))
    out = tool.run(tool.args_model.model_validate({"text": "1. 投标人须在本地设有分支机构"}))
    assert "未取到证据" in out["text"]
    assert DISCLAIMER in out["text"]  # 失败也要带免责，不返回半截内容
