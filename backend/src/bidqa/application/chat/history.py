"""聊天历史用例（docs/01 §3.1 B1 + C7 压缩）：PG 读写与游客进程内缓存。

从 chat_stream 归位（重构 C3）。问答对追加与标题兜底在此唯一实现
（清债 #4：原 _persist/_compress/游客 append 三处各写一遍）——落库失败不抛
（能力型，结构性错误进日志）；压缩在收尾事件之后执行（5s 限时，不拖慢收尾）。
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from typing import Any, Callable

from bidqa.agent.loop import LoopResult
from bidqa.obs.tracing import set_attr, span

logger = logging.getLogger("bidqa.application.chat.history")

HISTORY_TURNS = 6  # 进上下文的最近轮数（一轮 = user + assistant 两条消息）
HISTORY_MESSAGES = HISTORY_TURNS * 2  # 切片单位是 item，必须 ×2，否则只给模型 3 轮

# P2-6：同一会话的「读 items → 追加 → 写回」必须串行，否则两个标签页同时发问
# 会各自基于旧快照写回，后写者覆盖前者的问答对。单进程 workers=1，进程内锁即可。
_CONV_LOCKS: dict[str, threading.Lock] = {}
_CONV_LOCKS_GUARD = threading.Lock()
_CONV_LOCKS_MAX = 1024


def _conversation_lock(conv_id: str) -> threading.Lock:
    with _CONV_LOCKS_GUARD:
        lock = _CONV_LOCKS.get(conv_id)
        if lock is None:
            while len(_CONV_LOCKS) >= _CONV_LOCKS_MAX:
                _CONV_LOCKS.pop(next(iter(_CONV_LOCKS)), None)
            lock = threading.Lock()
            _CONV_LOCKS[conv_id] = lock
        return lock

CONV_SCHEMA_V = 2  # v2：assistant item 附 done 收尾结构+ts（刷新后回放来源/工具/图表）；v1 旧行读取兼容


def append_exchange(items: list[dict], question: str, answer: str) -> list[dict]:
    """问答对追加（唯一实现；PG 落库与游客内存历史共用；只服务模型上下文的二元形态）。"""
    return items + [{"role": "user", "content": question},
                    {"role": "assistant", "content": answer}]


def strip_last_exchange(items: list[dict]) -> list[dict]:
    """A7 重新生成：从历史去掉尾部的上一轮问答（当前问题由 loop 重新注入）。

    正常落库尾部是 [user, assistant]；若上次重跑中断只剩 [user]，一并去掉，
    避免同一问题在模型上下文里紧挨出现两次。"""
    out = list(items)
    if out and out[-1].get("role") == "assistant":
        out.pop()
    if out and out[-1].get("role") == "user":
        out.pop()
    return out


def replace_last_answer(items: list[dict], question: str, answer: str) -> list[dict]:
    """A7 重新生成：就地替换最后一条 assistant，不新增问答对（落库唯一实现）。"""
    out = list(items)
    if out and out[-1].get("role") == "assistant":
        out.pop()
    if out and out[-1].get("role") == "user":
        out.append({"role": "assistant", "content": answer})
    else:  # 历史不完整（空会话/尾部异常）→ 退回正常追加，保证可回放
        out = append_exchange(out, question, answer)
    return out


def title_of(row: dict | None, question: str) -> str:
    """会话标题：已有标题优先，否则取问题前 30 字（唯一实现）。"""
    return (row or {}).get("title") or question[:30]


def load_history(store: Any, conversation_id: str | None,
                 viewer: tuple[str | None, bool] | None = None
                 ) -> tuple[str | None, list[dict], str]:
    """加载会话（最近 N 轮 + 滚动摘要）；无 PG/无会话返回 (None, [], "")。

    viewer=(viewer_user_id, machine_domain) 时下推可见域（审计 P1-1 纵深）：
    越权会话视同不存在（空历史，与端点前置校验双保险）；None=内部调用不过滤
    （机器主 token 管理员级 / legacy 单机无用户域 / 测试桩单参签名兼容）。"""
    if not store or not conversation_id:
        return conversation_id, [], ""
    try:
        if viewer is not None:
            row = store.get_conversation(conversation_id, viewer_user_id=viewer[0],
                                         machine_domain=viewer[1])
        else:
            row = store.get_conversation(conversation_id)
    except Exception:
        return conversation_id, [], ""
    if not row:
        return conversation_id, [], ""
    messages = row.get("messages") or {}
    # 显式投影二元：v2 item 携带的 done/ts 只服务前端回放，不进模型上下文
    items = [{"role": m["role"], "content": m.get("content", "")}
             for m in messages.get("items", [])
             if m.get("role") in ("user", "assistant")][-HISTORY_MESSAGES:]
    return conversation_id, items, str(messages.get("summary", "") or "")


def persist_result(store: Any, conversation_id: str | None, question: str,
                   result: LoopResult, provider: str, prior_summary: str,
                   user_id: str | None = None,
                   done: dict | None = None,
                   replace_last: bool = False,
                   machine_domain: bool = False) -> str:
    """会话落库（messages JSONB 内含 schema_v）；失败不抛（能力型）。
    user_id=归属（docs/01 §3.1 会话隔离）：机器主 token/legacy 为 None（机器域）。
    done=收尾结构（build_done 产物，v2）：随最后一条 assistant item 落库，
    刷新后前端可回放来源/工具/图表；None 保持 v1 二元形态（旧调用方兼容）。
    replace_last=A7 重新生成：就地替换上一条 assistant（不追加重复问答对）。"""
    if not store:
        return conversation_id or ""
    # WP3：persist span（items 数/has_conversation/schema_v 白名单元数据；问答原文不入）
    with span("persist", has_conversation=bool(conversation_id),
              schema_v=CONV_SCHEMA_V) as persist_span:
        conv_id = conversation_id or str(uuid.uuid4())
        items: list[dict] = []
        try:
            with _conversation_lock(conv_id):
                row = store.get_conversation(conv_id)
                items = (row.get("messages") or {}).get("items", []) if row else []
                title = title_of(row, question)
                if replace_last:
                    items = replace_last_answer(items, question, result.answer)[-200:]
                else:
                    items = append_exchange(items, question, result.answer)[-200:]
                if done is not None and items and items[-1].get("role") == "assistant":
                    items[-1] = {**items[-1], "done": done, "ts": int(time.time() * 1000)}
                store.upsert_conversation(
                    conv_id, title,
                    {"schema_v": CONV_SCHEMA_V, "items": items,
                     "summary": prior_summary}, provider, user_id=user_id,
                    machine_domain=machine_domain)
                result.conversation_id = conv_id
        except Exception as exc:
            # 落库失败不再纯静默：类型+简述进日志（脱敏原则：只记结构性错误信息）
            logger.warning("会话落库失败 conv=%s: %s: %s",
                           conv_id[:8], type(exc).__name__, str(exc)[:160])
        set_attr(persist_span, "items", len(items))  # 落库 items 数（含本次问答对，上限 200）
    return conv_id


def compress_after_done(store: Any, conv_id: str, chat: Any, question: str,
                        result: LoopResult, prior_summary: str,
                        history_items: list[dict], user_id: str | None = None,
                        machine_domain: bool = False) -> None:
    """C7 压缩：在收尾事件之后执行（5s 限时，调用方负责限时），不拖慢收尾；
    失败=等同不开启（契约）。二次 upsert 保留原行 provider（审计 P1-11："" 曾把
    命名档选择覆盖丢失）并透传 user_id（P1-1 owner 守卫下必须同 owner 才能更新）。
    """
    if store is None or chat is None:
        return
    try:
        from bidqa.agent.compress import compress_history
        summary = compress_history(
            chat, append_exchange(history_items, question, result.answer),
            prior_summary=prior_summary, conversation_id=conv_id)
        if summary:
            with _conversation_lock(conv_id):
                row2 = store.get_conversation(conv_id)
                items2 = (row2.get("messages") or {}).get("items", [])
                store.upsert_conversation(conv_id, title_of(row2, question),
                                          {"schema_v": CONV_SCHEMA_V, "items": items2,
                                           "summary": summary},
                                          str(row2.get("provider", "") or ""),
                                          user_id=user_id,
                                          machine_domain=machine_domain)
    except Exception as exc:  # 压缩失败不影响问答，但要在日志留痕（v2.2：不再全静默）
        logger.warning("会话压缩失败 conv=%s: %s: %s", conv_id,
                       type(exc).__name__, str(exc)[:120])


def defer_compress(store: Any, conv_id: str, chat: Any, question: str,
                   result: LoopResult, prior_summary: str,
                   history_items: list[dict], user_id: str | None = None,
                   machine_domain: bool = False
                   ) -> Callable[[], None]:
    """压缩延后闭包：编排层先投递收尾事件，再执行本闭包（保持原时序）。"""
    return lambda: compress_after_done(store, conv_id, chat, question, result,
                                       prior_summary, history_items, user_id,
                                       machine_domain)


class GuestHistory:
    """游客会话的进程内历史（docs/01 §3.1 游客语义：不落库，多轮上下文仍可用）。

    TTL 1h、封顶 HISTORY_TURNS 轮、条目数有界、重启即失——与「关页即失」一致的
    诚实内存态（workers=1 允许进程内状态）。admin/user 会话不走这里（落 PG）。
    """

    TTL_SECONDS = 3600.0
    MAX_CONVERSATIONS = 256

    def __init__(self) -> None:
        self._data: dict[str, tuple[float, list[dict]]] = {}
        self._lock = threading.Lock()

    def load(self, conv_id: str | None) -> list[dict]:
        if not conv_id:
            return []
        with self._lock:
            entry = self._data.get(conv_id)
            if entry is None:
                return []
            ts, items = entry
            if time.monotonic() - ts > self.TTL_SECONDS:
                self._data.pop(conv_id, None)
                return []
            return list(items)

    def append(self, conv_id: str | None, question: str, answer: str) -> None:
        if not conv_id:
            return
        with self._lock:
            now = time.monotonic()
            ts, items = self._data.get(conv_id, (now, []))
            items = append_exchange(items, question, answer)[-HISTORY_MESSAGES:]
            self._data[conv_id] = (now, items)
            if len(self._data) > self.MAX_CONVERSATIONS:  # 有界防泄漏：丢最旧一半
                for key in sorted(self._data, key=lambda k: self._data[k][0])[
                        :self.MAX_CONVERSATIONS // 2]:
                    self._data.pop(key, None)

    def replace_last_answer(self, conv_id: str | None, question: str, answer: str) -> None:
        """A7 重新生成：替换游客内存历史最后一条回答（不追加重复问答对）。"""
        if not conv_id:
            return
        with self._lock:
            entry = self._data.get(conv_id)
            if entry is None:
                return
            items = replace_last_answer(entry[1], question, answer)[-HISTORY_MESSAGES:]
            self._data[conv_id] = (time.monotonic(), items)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


guest_history = GuestHistory()
