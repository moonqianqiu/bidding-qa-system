"""PgConn 连接参数构造（不连库）：空密码不得吞掉 connect_timeout。"""

from __future__ import annotations

from bidqa.database.connection import PgConn


def test_empty_password_keeps_connect_timeout() -> None:
    """回归：曾用 f-string 拼 conninfo，空密码使 libpq 把
    `connect_timeout=5` 当成密码值，服务离线时连接无限挂起（不是 5031 降级）。"""
    c = PgConn("127.0.0.1", 5432, "bidqa", "postgres", "")
    assert c._connect_kwargs == {
        "host": "127.0.0.1",
        "port": 5432,
        "dbname": "bidqa",
        "user": "postgres",
        "connect_timeout": 5,
    }
