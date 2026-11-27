"""P1-5 收口（2026-11-27）：判「是否仍在用种子口令」改**种子指纹比对**。

背景：口令是加盐哈希，同一口令每次结果不同——**不能**拿"默认口令的新哈希"去比库里的。
所以种子那一刻把写进 `users.password_hash` 的**同一串**另存到
`app_settings.admin_seed_hash`，之后只做哈希对哈希，源码里不再需要默认口令明文。

三态语义：True=仍是种子口令（告警）/ False=已改 / **None=判不了**（旧库无指纹或账号不存在）。
None 绝不能当 False 呈现——"判不了"和"没问题"是两件事。
"""

from __future__ import annotations

from typing import Any

from bidqa.auth.store import UsersStore


class _Cursor:
    def __init__(self, row: dict[str, Any] | None, rowcount: int = 0):
        self._row = row
        self.rowcount = rowcount

    def fetchone(self) -> dict[str, Any] | None:
        return self._row


class _Conn:
    """按 SQL 关键字分派的假库：只实现 seed / 指纹查询用到的几种语句。"""

    def __init__(self) -> None:
        self.users: list[dict[str, Any]] = []
        self.settings: dict[str, str] = {}
        self.sqls: list[str] = []

    def execute(self, sql: str, params: Any = None) -> _Cursor:
        flat = " ".join(sql.split())
        self.sqls.append(flat)
        if flat.startswith("SELECT count(*) AS n FROM users"):
            return _Cursor({"n": len(self.users)})
        if "INSERT INTO users" in flat:
            self.users.append({"id": params[0], "username": params[1],
                               "password_hash": params[2], "role": "admin"})
            return _Cursor(None)
        if "INSERT INTO app_settings" in flat and "admin_seed_hash" in flat:
            self.settings["admin_seed_hash"] = params[0]
            return _Cursor(None)
        if "INSERT INTO app_settings" in flat:  # guest_enabled 种子
            self.settings.setdefault("guest_enabled", "true")
            return _Cursor(None)
        if "FROM app_settings WHERE key = 'admin_seed_hash'" in flat:
            val = self.settings.get("admin_seed_hash")
            return _Cursor({"value": val} if val else None)
        if "SELECT password_hash" in flat:
            row = next((u for u in self.users if u["username"] == params[0]), None)
            return _Cursor({"password_hash": row["password_hash"],
                            "role": row.get("role", "admin")} if row else None)
        if "UPDATE users SET password_hash" in flat:
            for u in self.users:
                if u["username"] == params[1]:
                    u["password_hash"] = params[0]
                    return _Cursor(None, rowcount=1)
            return _Cursor(None, rowcount=0)
        if "DELETE FROM sessions" in flat:
            return _Cursor(None, rowcount=0)
        return _Cursor(None)

    def transaction(self):
        import contextlib

        return contextlib.nullcontext()

    def commit(self) -> None:
        pass


class _Pg:
    def __init__(self, conn: _Conn):
        self._conn = conn

    def connection(self) -> _Conn:
        return self._conn


def _store() -> tuple[UsersStore, _Conn]:
    conn = _Conn()
    return UsersStore(_Pg(conn)), conn


def test_seed_stores_same_hash_as_fingerprint() -> None:
    """种子同事务写指纹，且指纹**必须等于** users 里那串哈希（否则判定永远 False）。"""
    store, conn = _store()
    assert store.seed_if_empty("admin", "pw-seed") is True
    assert conn.settings["admin_seed_hash"] == conn.users[0]["password_hash"]
    assert store.is_seed_password("admin") is True


def test_password_change_breaks_fingerprint() -> None:
    """改密后哈希变 → 不再是种子口令（False，不是 None）。"""
    store, conn = _store()
    store.seed_if_empty("admin", "pw-seed")
    conn.users[0]["password_hash"] = "$2b$12$changedhashchangedhashchange"  # 模拟 reset
    assert store.is_seed_password("admin") is False


def test_legacy_db_without_fingerprint_returns_none() -> None:
    """旧库没有 admin_seed_hash → 判不了（None），不得当成「没问题」。"""
    store, conn = _store()
    conn.users.append({"id": "u1", "username": "admin", "password_hash": "$2b$old"})
    assert store.is_seed_password("admin") is None


def test_unknown_user_returns_none() -> None:
    store, conn = _store()
    store.seed_if_empty("admin", "pw-seed")
    assert store.is_seed_password("ghost") is None


def test_reset_keeps_original_fingerprint_and_reports_changed() -> None:
    """改密后：指纹仍是原来那串（DO NOTHING），当前哈希已变 -> False（不误报）。"""
    store, conn = _store()
    store.seed_if_empty("admin", "pw-seed")
    seeded = conn.settings["admin_seed_hash"]
    assert store.reset_password("admin", "pw-strong") == 0
    assert conn.settings["admin_seed_hash"] == seeded
    assert store.is_seed_password("admin") is False


def test_legacy_db_self_heals_on_reset() -> None:
    """旧库无指纹：reset 时把「即将被替换的哈希」记为指纹 -> 之后不再永久「无法判定」。"""
    store, conn = _store()
    legacy_hash = "$2b$12$legacyhashlegacyhashlegacy"
    conn.users.append({"id": "u1", "username": "admin", "password_hash": legacy_hash})
    assert store.is_seed_password("admin") is None
    store.reset_password("admin", "pw-strong")
    assert conn.settings["admin_seed_hash"] == legacy_hash
    assert store.is_seed_password("admin") is False


def test_non_admin_reset_does_not_pollute_fingerprint() -> None:
    """非 admin 改密不得写指纹（曾把集成测试用户哈希写成管理员指纹 → doctor 假阴性）。"""
    store, conn = _store()
    conn.users.append({"id": "u2", "username": "IT-console-reset",
                       "password_hash": "$2b$12$ithashithashithash", "role": "user"})
    store.reset_password("IT-console-reset", "pw-new")
    assert "admin_seed_hash" not in conn.settings
