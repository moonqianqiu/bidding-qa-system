"""会话可见域与 owner 守卫（纯 SQL 构造，不连库）。"""

from __future__ import annotations

from typing import Any, cast

from bidqa.database.connection import PgConn
from bidqa.database.conversations import ConversationStore


class _FakeConn:
    def __init__(self) -> None:
        self.sql = ""
        self.params: tuple[Any, ...] = ()

    def execute(self, sql: str, params: tuple[Any, ...] = ()):
        self.sql = sql
        self.params = params
        return self

    def connection(self):
        return self

    def commit(self) -> None:
        pass


def _store() -> tuple[ConversationStore, _FakeConn]:
    conn = _FakeConn()
    return ConversationStore(cast(PgConn, conn)), conn


def test_visibility_triplet() -> None:
    assert ConversationStore._visibility(None, True) == ("user_id IS NULL", [])
    assert ConversationStore._visibility(None, False) == ("", [])
    assert ConversationStore._visibility("u1", False) == ("user_id = %s", ["u1"])
    sql, params = ConversationStore._visibility("admin", True)
    assert "user_id IS NULL" in sql and "user_id = %s" in sql
    assert params == ["admin"]


def test_upsert_allows_admin_to_continue_machine_row_without_changing_owner() -> None:
    store, conn = _store()
    store.upsert_conversation("c1", "标题", {"schema_v": 2, "items": []}, "p",
                              user_id="admin", machine_domain=True)
    assert "OR (%s AND conversations.user_id IS NULL)" in conn.sql
    assert "SET title = EXCLUDED.title" in conn.sql
    assert "user_id = " not in conn.sql.split("DO UPDATE SET", 1)[1]  # UPDATE 不碰 owner
    assert conn.params[-1] is True
