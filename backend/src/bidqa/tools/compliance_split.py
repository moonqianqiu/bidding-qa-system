"""招标文件条款切分（check_compliance 专用）。

为什么不用 `ingest/enhance_split.split_text`：那套切分面向**法规体例**，只认
「第X章 / 第X条」；招标文件的 `1.` / `1.1.1` / `（一）` / `一、` 编号会被整段吞进
500 字兜底块（2026-11-27 实测：带编号的招标文本只有「第3条」被切出）。本模块
只做一件事：把用户粘贴的条款原文按**招标体例**切成逐条，纯正则、零依赖。

优先级（强 → 弱）：`第X条` > `1.1.1` > `1.1` > `1.` > `（一）` > `一、` > 换行；
单条超过 `max_len` 字时按句末标点再切（避免一段几百字把检索问句稀释）。
"""

from __future__ import annotations

import re

# 行首编号（允许缩进与全角空格）：命中即视为「新条款开始」
_CLAUSE_START = re.compile(
    r"^\s*(?:"
    r"第[一二三四五六七八九十百零〇\d]+条"          # 法规体例也给切（用户可能贴法条）
    r"|[（(][一二三四五六七八九十\d]+[)）]"          # （一）/(1)
    r"|[一二三四五六七八九十]+、"
    r"|\d+(?:\.\d+)+"                               # 1.1 / 1.1.1（多级编号，无尾标点）
    r"|\d+[.、)）]"                                 # 1. / 1) / 1、
    r")\s*"
)

# 句末再切（超长条款按这个劈开）
_SENTENCE_END = re.compile(r"(?<=[。；;])")

MAX_CLAUSE_CHARS = 200  # 单条上限：超过就按句末劈（检索问句模板放不下太长正文）


def _split_long(text: str, max_len: int) -> list[str]:
    """超长条款按句末标点劈开，保持每段 ≤ max_len（劈不动就硬截）。"""
    if len(text) <= max_len:
        return [text]
    out: list[str] = []
    buf = ""
    for piece in _SENTENCE_END.split(text):
        if not piece:
            continue
        if len(buf) + len(piece) > max_len and buf:
            out.append(buf)
            buf = ""
        buf += piece
        while len(buf) > max_len:  # 单句本身就超长：硬截（不丢字符）
            out.append(buf[:max_len])
            buf = buf[max_len:]
    if buf.strip():
        out.append(buf)
    return [c.strip() for c in out if c.strip()]


def split_clauses(text: str, *, max_clauses: int = 8,
                  max_len: int = MAX_CLAUSE_CHARS) -> list[str]:
    """把一段招标/法规文本切成逐条（保序、去空、单条限长）。

    行为约定：
    - 首行没有编号也保留为第 1 条（用户常直接贴一句要求）；
    - 连续多个编号行各自成条；
    - 编号行之间的续行并入**上一条**（条款正文常换行书写）；
    - 结果按 `max_clauses` 截断（调用方负责在输出里注明「仅审查前 N 条」）。
    """
    lines = [ln.rstrip() for ln in (text or "").splitlines()]
    blocks: list[str] = []
    cur: list[str] = []
    for ln in lines:
        if not ln.strip():
            continue
        if _CLAUSE_START.match(ln):
            if cur:
                blocks.append(" ".join(cur).strip())
            cur = [_CLAUSE_START.sub("", ln, count=1).strip() or ln.strip()]
        else:
            cur.append(ln.strip())
    if cur:
        blocks.append(" ".join(cur).strip())

    clauses: list[str] = []
    for block in blocks:
        clauses.extend(_split_long(block, max_len))
    return [c for c in clauses if c][:max_clauses]
