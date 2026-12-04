"""PG 连接管理（docs/01 §4.3）：schema.sql 幂等建表 + 连接惰性建立 + 断线重连。

从 postgres.py 拆出（重构 C2）：连接/事务/建表是本模块唯一职责——业务查询在
bp_repo，会话存储在 conversations，反馈存储在 feedback；PgClient 名称退役。

**autocommit=True（2026-11-08）**：读查询不再滞留「闲置在事务中」——schema.sql
引入 ALTER TABLE（ACCESS EXCLUSIVE）后，常驻连接若持 AccessShareLock 不放，
任何进程重跑 ensure_schema 都会永久排队（实测事故：backend 读过 conversations
后 pytest 全量卡死）。单语句自动提交；多语句写路径用 conn.transaction() 保原子。
"""

from __future__ import annotations

import datetime as _dt
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any, LiteralString, cast

import psycopg
from psycopg.rows import dict_row

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


class PgConn:
    """连接惰性建立 + 断线重连；ensure_schema 幂等（docs/01 §4.3 开发友好约定）。"""

    def __init__(self, host: str, port: int, dbname: str, user: str, password: str,
                 connect_timeout: int = 5):
        # 用关键字参数而不是拼 conninfo 字符串：空密码会让 "password= connect_timeout=5"
        # 被 libpq 解析成 password="connect_timeout=5"，连接超时随之丢失（服务离线时
        # 请求会无限挂起，而不是按 5031 降级）。
        self._connect_kwargs: dict[str, Any] = {
            "host": host,
            "port": port,
            "dbname": dbname,
            "user": user,
            "connect_timeout": connect_timeout,
        }
        if password:
            # 空密码不传：交给 libpq 的 peer/trust 或 PGPASSWORD/.pgpass 解析，
            # 避免显式空串把本地免密认证挡掉。
            self._connect_kwargs["password"] = password
        self._conn: psycopg.Connection[dict[str, Any]] | None = None

    def connection(self) -> psycopg.Connection[dict[str, Any]]:
        if self._conn is not None and not self._conn.closed:
            return self._conn
        conn = cast(psycopg.Connection[dict[str, Any]],
                    psycopg.connect(**self._connect_kwargs, row_factory=dict_row,
                                    autocommit=True))
        self._conn = conn
        return conn

    def execute(self, query: str,
                params: Sequence[Any] | None = None) -> psycopg.Cursor[dict[str, Any]]:
        """统一执行入口：SQL 在此收口（动态拼接只允许经此，类型上显式标明可信）。

        psycopg 3.2 起 `execute` 形参是 `LiteralString`，用于拦截外部输入拼 SQL。
        本仓 SQL 全部来自常量或内部白名单拼接（表名/排序方向），不来自请求原文，
        因此在唯一入口 `cast` 一次，避免 33 处调用点各写一遍 ignore。
        """
        conn = self.connection()
        if params is None:
            return conn.execute(cast(LiteralString, query))
        return conn.execute(cast(LiteralString, query), params)

    def ensure_schema(self) -> None:
        """schema.sql 单一事实来源：按分号拆分逐条幂等执行（单事务保全有或全无）。"""
        script = SCHEMA_PATH.read_text(encoding="utf-8")
        statements = [s.strip() for s in script.split(";")
                      if s.strip() and not all(
                          line.strip().startswith("--") or not line.strip()
                          for line in s.strip().splitlines())]
        conn = self.connection()
        with conn.transaction():  # autocommit 连接下显式包事务：DDL 全有或全无
            for stmt in statements:
                self.execute(stmt)

    def ping(self) -> bool:
        try:
            self.connection().execute("SELECT 1")
            return True
        except psycopg.Error:
            self._conn = None
            return False

    def commit(self) -> None:
        self.connection().commit()

    def close(self) -> None:
        if self._conn is not None and not self._conn.closed:
            self._conn.close()


def pg_json(value: Any) -> str:
    """PG JSONB 参数序列化（日期时间 ISO 化，其余 str 兜底）；存储模块共用。"""
    return json.dumps(value, ensure_ascii=False, default=_json_default)


def _json_default(value: Any) -> str:
    if isinstance(value, (_dt.date, _dt.datetime)):
        return value.isoformat()
    return str(value)
