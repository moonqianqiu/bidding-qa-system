"""会话存储（docs/01 §3.1 B1 + B12 控制台旁路）：CRUD + 可见域三元组 + 全库管理。

从 postgres.py 拆出（重构 C2）：可见域语义——viewer=None+machine_domain=True →
仅 NULL（机器域）；viewer=U+True → NULL 或本人（人类 admin）；viewer=U+False →
仅本人（普通用户）；viewer=None+False → 不过滤（进程内历史加载等内部调用）。
控制台全库管理走独立方法（LEFT JOIN users），不改动聊天页可见域三元组。
"""

from __future__ import annotations

import re
from typing import Any

from bidqa.database.connection import PgConn, pg_json

_RE_UUID = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def is_uuid(value: str) -> bool:
    return bool(_RE_UUID.match(value or ""))


class ConversationStore:
    """conversations 表访问（持 PgConn 复用连接）。"""

    def __init__(self, conn: PgConn) -> None:
        self._conn = conn

    def connection(self):
        return self._conn.connection()

    @staticmethod
    def _visibility(viewer_user_id: str | None, machine_domain: bool) -> tuple[str, list]:
        """可见域 SQL 片段（模块 docstring 三元组语义）。"""
        if viewer_user_id is None and machine_domain:
            return "user_id IS NULL", []
        if viewer_user_id is None:
            return "", []
        if machine_domain:
            return "(user_id IS NULL OR user_id = %s)", [viewer_user_id]
        return "user_id = %s", [viewer_user_id]

    def upsert_conversation(self, conv_id: str, title: str, messages: dict,
                            provider: str = "", user_id: str | None = None,
                            machine_domain: bool = False) -> None:
        """归属仅在 INSERT 时写入；ON CONFLICT 的 UPDATE 带 owner 守卫（审计 P1-1
        存储层）：owner 不同的更新整条拒绝（回答/标题/provider 不得写进他人会话）；
        NULL（机器域）行仅机器域可更新（NULL IS NOT DISTINCT FROM NULL=真）。
        machine_domain=True：admin/机器 token 可续写 NULL 行，但只更新内容、
        不改 owner（UPDATE 不碰 user_id）——读侧与写侧同源，避免“看得到、写不进”。"""
        self._conn.execute(
            "INSERT INTO conversations (id, title, messages, provider, user_id, updated_at) "
            "VALUES (%s, %s, %s, %s, %s, now()) "
            "ON CONFLICT (id) DO UPDATE SET title = EXCLUDED.title, "
            "messages = EXCLUDED.messages, provider = EXCLUDED.provider, updated_at = now() "
            "WHERE conversations.user_id IS NOT DISTINCT FROM EXCLUDED.user_id "
            "   OR (%s AND conversations.user_id IS NULL)",
            (conv_id, title, pg_json(messages), provider, user_id, machine_domain),
        )
        self.connection().commit()

    def get_conversation(self, conv_id: str, viewer_user_id: str | None = None,
                         machine_domain: bool = False) -> dict | None:
        cond, params = self._visibility(viewer_user_id, machine_domain)
        sql = ("SELECT id::text, title, messages, provider, created_at, updated_at "
               "FROM conversations WHERE id = %s")
        if cond:
            sql += f" AND {cond}"
        row = self._conn.execute(sql, (conv_id, *params)).fetchone()
        return dict(row) if row else None

    def list_conversations(self, limit: int = 50, viewer_user_id: str | None = None,
                           machine_domain: bool = False) -> list[dict]:
        cond, params = self._visibility(viewer_user_id, machine_domain)
        sql = ("SELECT id::text, title, provider, created_at, updated_at "
               "FROM conversations")
        if cond:
            sql += f" WHERE {cond}"
        sql += " ORDER BY updated_at DESC LIMIT %s"
        rows = self._conn.execute(sql, (*params, limit)).fetchall()
        return [dict(r) for r in rows]

    def delete_conversation(self, conv_id: str, viewer_user_id: str | None = None,
                            machine_domain: bool = False) -> bool:
        cond, params = self._visibility(viewer_user_id, machine_domain)
        sql = "DELETE FROM conversations WHERE id = %s"
        if cond:
            sql += f" AND {cond}"
        cur = self._conn.execute(sql, (conv_id, *params))
        self.connection().commit()
        return cur.rowcount > 0

    def rename_conversation(self, conv_id: str, title: str,
                            viewer_user_id: str | None = None,
                            machine_domain: bool = False) -> bool:
        cond, params = self._visibility(viewer_user_id, machine_domain)
        sql = "UPDATE conversations SET title = %s, updated_at = now() WHERE id = %s"
        if cond:
            sql += f" AND {cond}"
        cur = self._conn.execute(sql, (title, conv_id, *params))
        self.connection().commit()
        return cur.rowcount > 0

    # ── B12 全库会话管理（admin 控制台旁路；不走可见域三元组）──
    @staticmethod
    def _empty_shell_cond() -> str:
        """空壳判定：items 里没有 assistant 回复（items 缺失一并视为空壳）；
        调用方需再拼 updated_at 保护窗条件（防误删刚流式完成的活跃会话）。"""
        return ("NOT COALESCE(messages->'items' @> "
                "'[{\"role\":\"assistant\"}]'::jsonb, false)")

    @staticmethod
    def _admin_where(q: str, date_from: str | None, date_to: str | None) -> tuple[str, list[Any]]:
        """管理视图过滤条件（单入口，列表与计数共用，避免两处漂移）。

        q → title ILIKE（转义 % _ \\）；date_from/date_to → updated_at 日期区间，
        **两端都含当天**（date_to 用 `< 次日` 开区间，避免 23:59:59.999 漏行）。
        列名带 `c.` 前缀：两条 SQL 都把 conversations 别名为 c。"""
        from bidqa.database.bp_schema import escape_like

        clauses: list[str] = []
        params: list[Any] = []
        if q:
            clauses.append("c.title ILIKE %s ESCAPE '\\'")
            params.append(f"%{escape_like(q)}%")
        if date_from:
            clauses.append("c.updated_at >= %s::date")
            params.append(date_from)
        if date_to:
            clauses.append("c.updated_at < (%s::date + 1)")
            params.append(date_to)
        return (" WHERE " + " AND ".join(clauses) if clauses else ""), params

    def list_all_conversations(self, limit: int = 200, q: str = "",
                               offset: int = 0, date_from: str | None = None,
                               date_to: str | None = None) -> list[dict]:
        """控制台全库列表（LEFT JOIN users 取属主名；LEFT JOIN feedback 聚合 👍/👎；
        q 对 title ILIKE 过滤；date_from/date_to 过滤 updated_at）。
        owner 为 NULL = 机器域（user_id 亦为 NULL）。"""
        sql = ("SELECT c.id::text AS id, c.title, c.provider, c.updated_at, "
               "c.user_id::text AS user_id, u.username AS owner, "
               "c.messages->'items' AS items, "
               "(messages->'items' @> '[{\"role\":\"assistant\"}]'::jsonb) AS has_reply, "
               "coalesce(f.up, 0) AS feedback_up, coalesce(f.down, 0) AS feedback_down "
               "FROM conversations c "
               "LEFT JOIN users u ON u.id = c.user_id "
               "LEFT JOIN (SELECT conversation_id,"
               "                  count(*) FILTER (WHERE rating = 'up') AS up,"
               "                  count(*) FILTER (WHERE rating = 'down') AS down"
               "           FROM feedback GROUP BY conversation_id) f"
               "       ON f.conversation_id = c.id")
        where, params = self._admin_where(q, date_from, date_to)
        sql += where + " ORDER BY c.updated_at DESC LIMIT %s OFFSET %s"
        params += [limit, offset]
        # 动态拼接的 SQL 为 str（where 由 _admin_where 生成、参数走 params 绑定）；
        # PgConn.execute 是唯一可信入口（内部 cast LiteralString），调用点不再逐个 ignore。
        return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def count_all_conversations(self, q: str = "", date_from: str | None = None,
                                date_to: str | None = None) -> int:
        """同口径计数（分页用）：过滤条件与列表共用 `_admin_where`。"""
        where, params = self._admin_where(q, date_from, date_to)
        row = self._conn.execute(
            f"SELECT count(*) AS n FROM conversations c{where}", params).fetchone()
        return int(row["n"]) if row is not None else 0

    def empty_conversations(self, protect_minutes: int = 10) -> dict[str, Any]:
        """空壳盘点（purge 预览）：{count, samples(标题×≤20)}；保护窗默认 10 分钟。"""
        cond = (f"{self._empty_shell_cond()} "
                "AND updated_at < now() - make_interval(mins => %s)")
        row = self._conn.execute(
            f"SELECT count(*) AS n FROM conversations WHERE {cond}",
            (protect_minutes,)).fetchone()
        n = int(row["n"]) if row is not None else 0
        samples = [r["title"] for r in self._conn.execute(
            f"SELECT title FROM conversations WHERE {cond} "
            "ORDER BY updated_at DESC LIMIT 20", (protect_minutes,)).fetchall()]
        return {"count": n, "samples": samples}

    def purge_empty_conversations(self, protect_minutes: int = 10) -> int:
        """删除空壳会话（同盘点条件）；返回删除行数。"""
        cur = self._conn.execute(
            f"DELETE FROM conversations WHERE {self._empty_shell_cond()} "
            "AND updated_at < now() - make_interval(mins => %s)", (protect_minutes,))
        self.connection().commit()
        return max(cur.rowcount, 0)
