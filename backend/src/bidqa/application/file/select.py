"""聊天附件「按问题选段」：块级 BM25 打分 → 预算内挑相关块。

设计（用户 2026-12-01 拍板）：
- 解析阶段只抽取+分块，不截断；**发送阶段**拿到问题后，在这里挑「最相关」的块，
  在字符预算内注入——于是大文件不再「按页序前 N 千字」，而是「最相关块的 N 千字」。
- 纯本地：jieba 分词 + BM25 烘焙权重（复用 `rag.bm25`），**零外部 API、零嵌入成本**。
- 导入期不拉 jieba：`rag.bm25` 在函数内**惰性导入**（导入守卫口径）。

不依赖任何 web/框架；只依赖 parse 的 `_cut`（同样惰性导入，避免顶层拉 pdfplumber）。
"""

from __future__ import annotations

from typing import List, Tuple

Block = Tuple[int, str]


def _unit_cn(unit: str) -> str:
    return "段" if unit == "block" else "页"


def _marker(n: int, unit: str) -> str:
    return f"【第{n}{_unit_cn(unit)}】\n"


def _cut(text: str, limit: int) -> tuple[str, bool]:
    """行边界截断（与 parse._cut 同口径；此处内联以免顶层 import 拉 pdfplumber）。"""
    if len(text) <= limit:
        return text, False
    cut = text.rfind("\n", 0, limit)
    if cut < limit * 0.5:
        cut = limit
    return text[:cut].rstrip(), True


def _take_in_order(blocks: List[Block], budget: int, unit: str
                   ) -> tuple[List[Block], bool, List[int]]:
    """兜底：按原顺序取块直到预算用完（等同旧「从头截断」，但仅在无相关命中时用）。"""
    chosen: List[Block] = []
    used = 0
    for n, body in blocks:
        marker = _marker(n, unit)
        room = budget - used - len(marker) - 2
        if room <= 0:
            break
        if not body:
            continue
        body2, cut = _cut(body, room)
        if not body2 and chosen:
            continue
        chosen.append((n, body2))
        used += len(marker) + len(body2) + 2
        if cut:
            break
    return chosen, True, [n for n, _ in chosen]


def select_blocks(blocks: List[Block], question: str, budget: int,
                  unit: str = "page") -> tuple[List[Block], bool, List[int]]:
    """选出注入用的块。

    返回 (chosen_blocks[按原顺序], truncated, chosen_labels)。
    - 全部块字符数 ≤ budget → 原样返回（truncated=False）；
    - 否则按问题 BM25 打分挑相关块填满预算（truncated=True）。
    """
    blocks = [(int(n), (body or "")) for n, body in blocks]
    if not blocks:
        return [], False, []
    total = sum(len(_marker(n, unit)) + len(body) + 2 for n, body in blocks)
    if budget <= 0:
        return [], True, []
    if total <= budget:
        return list(blocks), False, [n for n, _ in blocks]

    q = (question or "").strip()
    if not q:
        return _take_in_order(blocks, budget, unit)
    try:  # 惰性导入：仅发送选段时才拉起 jieba，导入本模块不触发
        from bidqa.rag.bm25 import doc_weight, tokenize
    except Exception:  # jieba/rag 不可用 → 退回顺序截断（不阻塞）
        return _take_in_order(blocks, budget, unit)

    qset = set(tokenize(q))
    if not qset:
        return _take_in_order(blocks, budget, unit)

    dls = [len(tokenize(body)) if body else 0 for _, body in blocks]
    avgdl = (sum(dls) / len(dls)) if dls else 0.0
    scored: list[tuple[float, int, str]] = []
    for (n, body), dl in zip(blocks, dls):
        if not body:
            scored.append((0.0, n, body))
            continue
        tf: dict[str, int] = {}
        for w in tokenize(body):
            tf[w] = tf.get(w, 0) + 1
        score = sum(doc_weight(float(c), float(dl), avgdl)
                    for w, c in tf.items() if w in qset)
        scored.append((score, n, body))

    scored.sort(key=lambda x: (-x[0], x[1]))
    chosen: List[Block] = []
    used = 0
    for score, n, body in scored:
        if not body:
            continue
        if score <= 0 and chosen:  # 已命中相关块后，不再用 0 分块凑数
            break
        marker = _marker(n, unit)
        room = budget - used - len(marker) - 2
        if room <= 0:
            break
        body2, cut = _cut(body, room)
        if not body2 and chosen:
            continue
        chosen.append((n, body2))
        used += len(marker) + len(body2) + 2
        if cut:
            break
    if not chosen:  # 全 0 分（问题词与正文无交集）→ 顺序兜底
        return _take_in_order(blocks, budget, unit)
    chosen.sort(key=lambda x: x[0])
    return chosen, True, [n for n, _ in chosen]
