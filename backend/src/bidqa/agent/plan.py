"""WP5a Plan-and-Solve 复合问题规划（docs/02 C3 行为补充）。

触发：should_plan 启发式（确定性、零模型调用）命中复合问题 → 取数前**一次**
规划调用（主模型槽位 chat 参数，绝不碰 JUDGE_*）；计划以 [执行计划] 节并入
system prompt 驱动多轮取数。简单问题/开关关闭=零额外调用。
失败降级：规划调用失败或解析不出 → 返回 []（等同无计划，绝不阻塞回答）。
解析抗代码围栏与前后噪声；步骤 ≤3、每条 ≤80 字。
单进程约定（docs/01 §6）。
"""

from __future__ import annotations

import json
import re
from typing import Any

from bidqa.agent.clarify import is_underqualified

MAX_STEPS = 3
STEP_CHAR_LIMIT = 80
MIN_QUESTION_CHARS = 8    # 过短问题不规划（含澄清补充的短语）
FOLLOWUP_MAX_CHARS = 16   # 有历史时，短追问（指代性补充）不规划
PLAN_LENGTH_CHARS = 40    # 长复合问题直接规划

# 比较意图（2026-12-01 对抗集实测：原只认「对比」二字，"谁更高/哪个多/谁多"全漏）
_COMPARE_RE = re.compile(
    r"对比|比较|相比|谁更|哪个更|哪家更|谁多|谁少|谁高|谁低|"
    r"哪个.{0,10}(?:多|少|高|低|大|小)|哪家.{0,10}(?:多|少|高|低|大|小)|"
    r"和.{1,20}(?:比|对比)|与.{1,20}(?:比|对比)"
)
# 时序 / 并列动作（先查 A 再给 B、并列出…）——两种取数，规划有帮助
_SEQUENCE_RE = re.compile(r"先.{1,60}?(?:再|然后|接着)|并(?:列出|给出|统计|说明|提供|附上)")
# 多维分解（从 X 和 Y 两个维度）
_DIMENSION_RE = re.compile(r"两个维度|多个维度|各维度|从.{1,12}维度")
# 分布 × 排名 = 两组取数（各地市规模 + 前五）；单看「分布」不触发
_DISTRIBUTION_RE = re.compile(r"各地|各省|各市|各区|各地区|按地区|分布|各个")
_RANKING_RE = re.compile(r"排名|排行|前[一二三四五六七八九十\d]+|top\s*\d*", re.IGNORECASE)
# 双时间点（分别统计 2024 和 2025）与时间跨度（2023 到 2025）
_TWO_YEAR_RE = re.compile(r"\d{4}\s*年.{0,30}\d{4}\s*年")
_YEAR_RANGE_RE = re.compile(r"\d{4}\s*[到至~\-—]\s*\d{4}")
# 数据类意图：长度规则不再无条件触发（法规长问句不该规划）
_DATA_INTENT_RE = re.compile(
    r"多少|数量|金额|总额|均价|平均|趋势|分布|排名|几个|几家|占比|比例|规模",
    re.IGNORECASE,
)
# 合规审查是单工具收口：条款再多也只调一次 check_compliance → 不规划
_COMPLIANCE_RE = re.compile(r"审查|是否合规|合规性|资格条款|招标条款")

_PLAN_SYSTEM = (
    "你是招投标问答的取数规划器。针对【问题】给出 1-3 步取数计划：每步一个动作、"
    "不超过 80 字，写明查什么数据（知识库/业务库/图谱/联网维度）与先后顺序；"
    "不写答案、不复述问题。只输出 JSON：{\"steps\": [\"第一步\", \"第二步\"]}。"
)


def should_plan(question: str, *, has_image: bool = False,
                history_turns: int = 0) -> bool:
    """True=建议出计划。启发式（确定性、无模型调用）：

    - 澄清判据命中（无限定数字题）→ False：应先追问不规划（澄清闸门优先）；
    - 过短问题（< 8 字）→ False；有历史时短追问（< 16 字）→ False（指代性补充
      靠历史上下文作答，规划反而引入噪声）；
    - 复合信号（任一命中即规划）：≥2 个问句 / 协调词（分别/对比/并且/以及/同时）/
      长度 ≥ 40 字 / 顿号列举多实体的中长问题（≥20 字）。
    has_image 不改变判定（视觉走独立槽位，计划只管取数）。
    """
    q = (question or "").strip()
    if not q or is_underqualified(q):
        return False
    if len(q) < MIN_QUESTION_CHARS:
        return False
    if history_turns > 0 and len(q) < FOLLOWUP_MAX_CHARS:
        return False
    # 合规审查单工具收口（条款再多也只调一次）→ 零规划调用
    if _COMPLIANCE_RE.search(q):
        return False
    # 强信号：比较 / 时序并列 / 多维分解
    if _COMPARE_RE.search(q) or _SEQUENCE_RE.search(q) or _DIMENSION_RE.search(q):
        return True
    # 分布 + 排名 = 两组取数
    if _DISTRIBUTION_RE.search(q) and _RANKING_RE.search(q):
        return True
    # 多年跨度 + 数据意图（趋势类）
    if _YEAR_RANGE_RE.search(q) and _DATA_INTENT_RE.search(q):
        return True
    # 「分别」只在真有多组对象时才算：双年份 / 顿号列举 / 并列动作 / 和·与 连接双对象
    # （原实现见「分别」即规划，把「前5个是哪些？分别多少？」这种单次 SQL 也误报）
    if "分别" in q and (_TWO_YEAR_RE.search(q) or "、" in q
                        or _SEQUENCE_RE.search(q) or "和" in q or "与" in q):
        return True
    # 长问句只在含数据意图时规划（原无条件：法规长问句也被规划）
    if len(q) >= PLAN_LENGTH_CHARS and _DATA_INTENT_RE.search(q):
        return True
    return q.count("、") >= 1 and len(q) >= 20


def build_plan(chat: Any, question: str, context_hint: str = "") -> list[str]:
    """规划调用（主模型槽位）。返回步骤列表（≤3 条、每条 ≤80 字）；
    任何失败/解析不出 → []（等同无计划，调用方零分支）。"""
    user = f"【问题】{question}"
    if context_hint:
        user += f"\n【补充】{context_hint}"
    try:
        raw = str(chat.chat([
            {"role": "system", "content": _PLAN_SYSTEM},
            {"role": "user", "content": user},
        ], temperature=0.1))
    except Exception:
        return []
    return parse_plan_steps(raw)


def parse_plan_steps(raw: str) -> list[str]:
    """解析规划输出：JSON {"steps": [...]}；步骤截到 3 条、每条截到 80 字。"""
    obj = extract_json_object(raw)
    if obj is None:
        return []
    steps = obj.get("steps")
    if not isinstance(steps, list):
        return []
    out: list[str] = []
    for item in steps:
        text = str(item).strip()
        if text:
            out.append(text[:STEP_CHAR_LIMIT])
        if len(out) >= MAX_STEPS:
            break
    return out


def extract_json_object(raw: str) -> dict[str, Any] | None:
    """抗代码围栏/前后噪声：取首个 { 到最后一个 } 的片段解析。
    解析失败或非对象 → None（plan/reflect 共用单入口）。"""
    text = (raw or "").strip()
    if not text:
        return None
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        obj = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) else None
