"""WP5a Reflection 证据自检（docs/02 C3 行为补充）。

触发：本轮至少执行过 1 个工具、尚未 hit_cap、且本轮（一次问答）未反思过 →
恰 1 次自检调用（主模型槽位 chat 参数，绝不碰 JUDGE_*）；
need_more=true 且还有剩余轮次 → 注入 [证据自检] 提示继续补查（最多 1 次反思）；
**不做答案后重写**（reset 流不涉及）。关闭/异常/无工具=零调用。
隐私白名单：自检上下文带问题原文 + 结构化取数摘要（工具名/是否空结果/关键计数）
+ **轻量证据线索**（来源标题、图表标题与标签）——让自检能判断"是否覆盖问题"，
但**材料正文（sources[].text）绝不进入**（2026-11-30 起；此前只给计数，自检看不到
覆盖度，几乎每条都误判 need_more=true）。
单进程约定（docs/01 §6）。
"""

from __future__ import annotations

from typing import Any

from bidqa.agent.plan import extract_json_object

HINT_CHAR_LIMIT = 120
REFLECT_SECTION_PREFIX = "[证据自检]"

_REFLECT_SYSTEM = (
    "你是招投标问答的证据自检器。根据【问题】与【取数摘要】判断现有证据是否足以"
    "完整回答问题。只输出 JSON：{\"need_more\": true, \"hint\": \"还缺什么、查什么\"} "
    "或 {\"need_more\": false, \"hint\": \"\"}。摘要会给出工具名、来源/图表条数，以及"
    "来源标题、图表标题与标签等线索；**只要存在与问题相关的来源或图表，一般就视为"
    "证据足够，不要因为看不到全文细节就判 need_more=true**。仅当摘要显示空结果/失败，"
    "或明显缺少问题要求的整个维度时才 need_more=true；hint 不超过 120 字，只写缺失项"
    "与建议取数动作，不写答案。"
)

REFLECT_HINT_SECTION = (
    REFLECT_SECTION_PREFIX + " 现有取数可能不足以完整回答问题，还缺：{hint}。"
    "如需补查请立即调用工具补齐；无法补齐处作答时如实说明「知识库未包含」。"
)


def reflect_on_evidence(chat: Any, question: str,
                        observations_summary: str) -> tuple[bool, str]:
    """证据自检调用（主模型槽位）。返回 (need_more, hint)；
    调用失败/解析不出 → (False, "")（等同证据足够，不补查、不阻塞）。"""
    try:
        raw = str(chat.chat([
            {"role": "system", "content": _REFLECT_SYSTEM},
            {"role": "user", "content":
                f"【问题】{question}\n【取数摘要】{observations_summary}"},
        ], temperature=0.1))
    except Exception:
        return False, ""
    return parse_verdict(raw)


def _as_bool(value: Any) -> bool:
    """宽松布尔：字符串 "false"/"no"/"0" 不能因非空被判真（bool("false")==True 的坑）。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes", "on", "是")
    if isinstance(value, (int, float)):
        return value != 0
    return bool(value)


def parse_verdict(raw: str) -> tuple[bool, str]:
    """解析自检输出：JSON {"need_more": bool, "hint": str}；hint 截到 120 字。"""
    obj = extract_json_object(raw)
    if obj is None:
        return False, ""
    hint = str(obj.get("hint") or "").strip()[:HINT_CHAR_LIMIT]
    return _as_bool(obj.get("need_more")), hint


def _brief(value: Any, limit: int) -> str:
    s = " ".join(str(value or "").split())
    return s[:limit] + ("…" if len(s) > limit else "")


def _evidence_clues(payload: dict[str, Any]) -> str:
    """轻量证据线索：来源标题 / 图表标题+标签（**不含 sources[].text 正文**）。"""
    clues: list[str] = []
    titles = [_brief(s.get("title"), 24) for s in (payload.get("sources") or [])
              if isinstance(s, dict) and s.get("title")]
    titles = [t for t in titles if t]
    if titles:
        clues.append("来源标题：" + " / ".join(titles[:3]))
    chart_bits: list[str] = []
    for ch in (payload.get("charts") or [])[:2]:
        if not isinstance(ch, dict):
            continue
        bit = _brief(ch.get("title"), 20) or "图表"
        labels = [_brief(it.get("label"), 14) for it in (ch.get("items") or [])[:4]
                  if isinstance(it, dict) and it.get("label")]
        if labels:
            bit += "（" + "、".join(labels) + "）"
        chart_bits.append(bit)
    if chart_bits:
        clues.append("图表：" + "；".join(chart_bits))
    out = "；".join(clues)
    return out[:240] + ("…" if len(out) > 240 else "")


def summarize_observations(outcomes: list[Any]) -> str:
    """结构化取数摘要（工具名/是否空结果/关键计数）+ 轻量证据线索（来源标题、图表标签）。

    只描述元数据与标题/标签，**绝不带 sources[].text 材料正文**（隐私白名单）。
    加线索是为了让自检判得准——此前只给计数，自检看不到覆盖度，几乎每条误判不足。
    """
    lines: list[str] = []
    for out in outcomes:
        name = str(getattr(getattr(out, "call", None), "name", "") or "unknown")
        payload = getattr(out, "payload", None) or {}
        if not getattr(out, "ok", False):
            lines.append(f"- {name}: 失败({payload.get('error')})")
            continue
        if payload.get("empty"):
            lines.append(f"- {name}: 空结果")
            continue
        counts: list[str] = []
        if sources := len(payload.get("sources") or []):
            counts.append(f"来源 {sources} 条")
        if charts := len(payload.get("charts") or []):
            counts.append(f"图表 {charts} 张")
        line = f"- {name}: " + ("；".join(counts) if counts else "有结果")
        clues = _evidence_clues(payload)
        if clues:
            line += f"；线索：{clues}"
        lines.append(line)
    return "\n".join(lines) if lines else "（无取数）"
