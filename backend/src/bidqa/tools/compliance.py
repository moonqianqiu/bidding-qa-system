"""D8 check_compliance：招标条款合规审查（辅助提示，不构成法律意见）。

设计取舍（2026-11-27 调研结论）：
- **确定性在前**：切分、检索问句、关键词初判都在工具内完成，模型只负责按证据定级与写建议；
- **成本封顶**：每条款 1 次检索（1 嵌入 + 1 重排），**不走 CRAG**（否则最坏翻 2.5 倍），
  条款数由 `max_clauses` 硬上限把住；条目并行（4 线程，与 ToolRunner 同量级）。
- **绝不编条款号**：无命中的条款如实标「库内无依据」——库内确实缺「不得指定检测机构」
  与「社保人数」两类禁止性条文（实测），编一个条号比不答更糟。
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from bidqa.rag.retrieve import Retriever
from bidqa.tools.base import BaseTool, empty_result, tool_result
from bidqa.tools.compliance_split import split_clauses

# 审查问句模板：问句里必须带「限制/排斥」语境，否则检索会漂到中性条文
REVIEW_TEMPLATE = "{clause} 是否违反政府采购法或招标投标法关于限制、排斥供应商的规定"

DISCLAIMER = "本结果为依据库内法规原文的辅助提示，不构成法律意见；最终以监管部门认定为准。"

MAX_WORKERS = 4

# 关键词规则表：命中即给「初判 + 应引条款」提示，检索证据仍会一并附上。
# no_evidence=True 表示库里**没有**这类禁止性条文（实测确认），不能引条号。
RULES: tuple[tuple[str, str, str, bool], ...] = (
    # (正则, 初判, 应引条款提示, 库内无依据)
    (r"所在地|本地|本省|本市|分支机构|注册地|设有.{0,6}(机构|公司|办事处)",
     "存疑", "政府采购法实施条例第二十条第（七）项", False),
    (r"特定行政区|本地业绩|本省业绩|特定行业|奖项|荣誉",
     "存疑", "政府采购法实施条例第二十条第（四）项", False),
    (r"品牌|专利|商标|指定.{0,6}供应商|仅限|唯一授权",
     "存疑", "政府采购法实施条例第二十条第（六）项", False),
    (r"注册资本|资产总额|营业收入|从业人员|员工人数|营收规模",
     "存疑", "《政府采购货物和服务招标投标管理办法》（87号令）第十七条", False),
    (r"保证金",
     "存疑", "政府采购法实施条例第三十三条（不超过预算金额 2%）", False),
    (r"最低投标限价|最低限价|底价|低于成本",
     "存疑", "招标投标法实施条例第二十七条（不得规定最低投标限价）", False),
    (r"技术参数|唯一|指向|须兼容|必须与原设备一致",
     "存疑", "政府采购法实施条例第二十条第（三）项", False),
    (r"检测机构|指定.{0,4}检测|认可实验室",
     "库内无依据", "", True),
    (r"社保|社会保险|缴纳人数",
     "库内无依据", "", True),
)


class CheckComplianceArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=4, max_length=4000,
                      description="招标文件条款原文（用户粘贴的资格条件/评分办法/技术要求段落）")
    max_clauses: int = Field(default=5, ge=1, le=8,
                             description="最多审查几条（成本上限，默认 5）")
    top_k: int = Field(default=3, ge=1, le=5,
                       description="每条条款取多少条法规证据（默认 3）")


def _classify(clause: str) -> tuple[str, str, bool]:
    """规则初判：返回 (初判, 应引条款提示, 是否库内无依据)。未命中 → 待判。"""
    for pattern, verdict, ref, no_evidence in RULES:
        if re.search(pattern, clause):
            return verdict, ref, no_evidence
    return "待判", "", False


def _review_one(retriever: Retriever, clause: str, top_k: int) -> dict[str, Any]:
    """单条审查：检索 + 规则初判。检索异常不外抛（一条坏不毁整表）。"""
    verdict, ref, no_evidence = _classify(clause)
    hits: list[Any] = []
    mode = ""
    degraded: list[str] = []
    try:
        result = retriever.retrieve(REVIEW_TEMPLATE.format(clause=clause), top_k=top_k)
        hits = list(result.hits)
        mode = result.mode
        degraded = list(result.degraded or [])
    except Exception as exc:  # 检索不可用 → 该条标「未取到证据」，其余条照常
        degraded = [f"检索异常: {type(exc).__name__}"]
    return {"clause": clause, "verdict": verdict, "ref": ref,
            "no_evidence": no_evidence, "hits": hits, "mode": mode,
            "degraded": degraded}


def _excerpt(text: str, limit: int = 90) -> str:
    flat = " ".join((text or "").split())
    return flat if len(flat) <= limit else flat[:limit] + "…"


def _short(clause: str, limit: int = 40) -> str:
    flat = " ".join(clause.split())
    return flat if len(flat) <= limit else flat[:limit] + "…"


class CheckComplianceTool(BaseTool[CheckComplianceArgs]):
    name = "check_compliance"
    description = (
        "招标条款合规审查（辅助提示）：用户**提供了招标文件条款/资格条件原文**、要求判断"
        "是否存在排他性、不合理条件或需要引法规依据时使用。返回逐条的"
        "「风险等级 + 法规依据（含条号）+ 建议」表格，并附法规原文摘录；"
        "回答时**保留该表格形态**（表后可补逐条说明），并保留末尾免责行。"
        "普通法规问答（问某条规定、某个流程怎么办）不要用本工具——走 search_knowledge。"
        "本工具输出不构成法律意见。"
    )
    args_model = CheckComplianceArgs

    def __init__(self, retriever: Retriever):
        self.retriever = retriever

    def run(self, args: CheckComplianceArgs) -> dict[str, Any]:
        clauses = split_clauses(args.text, max_clauses=args.max_clauses)
        if not clauses:
            return empty_result("未能从输入中识别出可审查的条款，请按「1. …」或「（一）…」"
                                "等编号逐条提供，或直接粘贴条款原文。")

        with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, len(clauses))) as pool:
            reviews = list(pool.map(
                lambda c: _review_one(self.retriever, c, args.top_k), clauses))

        rows: list[str] = []
        evidence: list[str] = []
        sources: list[dict[str, Any]] = []
        seen_sources: set[str] = set()
        degraded_any: list[str] = []
        missing = 0

        for i, rv in enumerate(reviews, start=1):
            if rv["no_evidence"]:
                verdict = "库内无依据"
                ref = "建议人工复核（库内无该类禁止性条文）"
                missing += 1
            elif rv["hits"]:
                verdict = rv["verdict"]
                top = rv["hits"][0]
                ref = rv["ref"] or f"{top.title}"
                if rv["verdict"] == "待判":
                    verdict = "存疑" if (top.score or 0) >= 0.6 else "未见明显限制"
            else:
                verdict = "未取到证据"
                ref = "库内无依据，建议人工复核"
                missing += 1
            rows.append(f"| {i} | {_short(rv['clause'])} | {verdict} | {ref} | "
                        f"{_suggest(verdict)} |")

            for h in rv["hits"][: args.top_k]:
                if h.id in seen_sources:
                    continue
                seen_sources.add(h.id)
                sources.append(h.as_source())
                evidence.append(f"[{len(sources)}] （{h.source_type}）{h.title}\n"
                                f"    {_excerpt(h.text)}")
            degraded_any.extend(rv["degraded"])

        head = [f"已审查 {len(reviews)} 条"
                + ("（输入已按 max_clauses 截断，仅审查前几条）"
                   if len(split_clauses(args.text, max_clauses=99)) > len(reviews) else "")
                + "。", "",
                "| # | 条款摘要 | 风险 | 依据 | 建议 |",
                "|---|---|---|---|---|",
                *rows]
        tail: list[str] = []
        if evidence:
            tail += ["", "**依据原文摘录**：", *evidence]
        if missing:
            tail += ["", f"注：{missing} 条在库内未找到对应禁止性条文，已如实标注"
                         "「库内无依据」而非编造条号。"]
        if degraded_any:
            tail += ["", f"（检索降级：{'、'.join(sorted(set(degraded_any)))}——"
                         "覆盖可能偏低，结论仅供参考）"]
        tail += ["", DISCLAIMER]

        return tool_result(text="\n".join(head + tail), sources=sources)


def _suggest(verdict: str) -> str:
    """按风险等级给一句可执行建议（不含具体改写，避免越界到"代拟文本"）。"""
    if verdict == "存疑":
        return "建议删除该限定或改为与履约能力直接相关的表述"
    if verdict == "库内无依据":
        return "建议按本单位合规流程人工复核"
    if verdict == "未取到证据":
        return "建议补充检索或人工复核"
    return "未见明显限制，保留原文即可"
