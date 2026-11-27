"""D8 条款切分器（`tools/compliance_split.py`）：招标体例编号必须切得开。

背景（2026-11-27 实测）：`ingest/enhance_split.split_text` 只认「第X章/第X条」，
带 `1.1 / （一）/ 一、` 编号的招标文本会整段落进 500 字兜底块——本切分器专为此而建。
"""

from __future__ import annotations

from bidqa.tools.compliance_split import split_clauses


def test_numeric_numbering_splits_each_line() -> None:
    text = "1. 投标人须具有独立法人资格\n1.1 注册资本不低于 500 万元\n2. 近三年无重大违法记录"
    out = split_clauses(text)
    assert out == ["投标人须具有独立法人资格", "注册资本不低于 500 万元", "近三年无重大违法记录"]


def test_chinese_and_paren_numbering() -> None:
    text = "一、资格要求\n（一）须在合肥市设有分支机构\n（二）须提供本地业绩不少于 3 个"
    out = split_clauses(text)
    assert out == ["资格要求", "须在合肥市设有分支机构", "须提供本地业绩不少于 3 个"]


def test_unnumbered_first_line_kept() -> None:
    """用户常直接贴一句要求：没有编号也要保留为第 1 条。"""
    assert split_clauses("投标人须具备建筑一级资质") == ["投标人须具备建筑一级资质"]


def test_continuation_lines_merge_into_previous_clause() -> None:
    text = "1. 投标人须在本地设有分支机构\n并在中标后 30 日内在本地注册\n2. 保证金不超过预算 2%"
    out = split_clauses(text)
    assert len(out) == 2
    assert "并在中标后 30 日内" in out[0]


def test_long_clause_split_by_sentence() -> None:
    clause = "投标人须满足下列条件：" + "第一项条件内容。" * 40  # 远超 200 字
    out = split_clauses(clause, max_len=200)
    assert len(out) > 1
    assert all(len(c) <= 200 for c in out)


def test_max_clauses_truncates_and_empty_input() -> None:
    text = "\n".join(f"{i}. 条款{i}" for i in range(1, 11))
    assert len(split_clauses(text, max_clauses=3)) == 3
    assert split_clauses("   \n\n  ") == []
