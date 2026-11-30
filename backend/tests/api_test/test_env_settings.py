"""高级设置 /api/system/settings/env 契约测试（admin-only · 掩码 · 白名单 · 原子写）。

红线：**不触碰真实 backend/.env**——每个用例把 resolve_env_path 指向 tmp_path。
覆盖：GET 密钥只回 is_set、非密钥回值；PUT 白名单/类型校验/布尔归一/留空不改密钥；
行级替换保留注释与顺序；写前备份 .env.bak；未知键 400/4001；admin 门禁 403。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import bidqa.application.admin.env_settings as env_app
from bidqa.main import create_app


@pytest.fixture(autouse=True)
def _reset_restart_flag():
    """进程内「待重启」标记隔离（模块级全局，防跨用例串味）。"""
    env_app.reset_restart_pending()
    yield
    env_app.reset_restart_pending()


def make_client(settings_factory, **extra):
    return TestClient(create_app(settings_factory(**extra)))


def _seed(tmp_path, text: str):
    path = tmp_path / ".env"
    path.write_text(text, encoding="utf-8")
    return path


def test_get_masks_secrets_and_returns_values(settings_factory, tmp_path, monkeypatch) -> None:
    path = _seed(tmp_path, "# 主模型\nCHAT_MODEL=foo\nCHAT_API_KEY=super-secret-key\n")
    monkeypatch.setattr(env_app, "resolve_env_path", lambda: path)
    client = make_client(settings_factory)
    body = client.get("/api/system/settings/env").json()

    items = {it["key"]: it for it in body["items"]}
    assert items["CHAT_MODEL"]["value"] == "foo"
    assert items["CHAT_API_KEY"]["is_set"] is True
    assert "value" not in items["CHAT_API_KEY"]          # 密钥不回值
    assert "super-secret-key" not in str(body)           # 全响应不含明文
    assert body["restart_required_after_save"] is True


def test_put_updates_whitelisted_leaves_secret_and_backs_up(settings_factory, tmp_path, monkeypatch) -> None:
    path = _seed(tmp_path, "# 注释保留\nCHAT_MODEL=foo\nCHAT_API_KEY=old-secret\n")
    monkeypatch.setattr(env_app, "resolve_env_path", lambda: path)
    client = make_client(settings_factory)
    r = client.put("/api/system/settings/env",
                   json={"updates": {"CHAT_MODEL": "bar", "CHAT_API_KEY": ""}})
    assert r.status_code == 200
    body = r.json()
    assert body["applied"] == ["CHAT_MODEL"]
    assert body["needs_restart"] == ["CHAT_MODEL"]

    text = path.read_text(encoding="utf-8")
    assert "# 注释保留" in text            # 保留注释
    assert "CHAT_MODEL=bar" in text        # 已更新
    assert "CHAT_API_KEY=old-secret" in text  # 密钥留空=未改
    assert (tmp_path / ".env.bak").exists()   # 写前备份


def test_put_rejects_unknown_key(settings_factory, tmp_path, monkeypatch) -> None:
    path = _seed(tmp_path, "CHAT_MODEL=foo\n")
    monkeypatch.setattr(env_app, "resolve_env_path", lambda: path)
    client = make_client(settings_factory)
    r = client.put("/api/system/settings/env",
                   json={"updates": {"EVIL_KEY": "x"}})
    assert r.status_code == 400
    body = r.json()
    assert body["error_code"] == 4001
    assert body["detail"]["errors"][0]["field"] == "EVIL_KEY"


def test_put_validates_type(settings_factory, tmp_path, monkeypatch) -> None:
    path = _seed(tmp_path, "CHAT_MODEL=foo\n")
    monkeypatch.setattr(env_app, "resolve_env_path", lambda: path)
    client = make_client(settings_factory)
    r = client.put("/api/system/settings/env",
                   json={"updates": {"POSTGRES_PORT": "not-a-number"}})
    assert r.status_code == 400 and r.json()["error_code"] == 4001


def test_put_bool_normalized(settings_factory, tmp_path, monkeypatch) -> None:
    path = _seed(tmp_path, "CHAT_MODEL=foo\n")
    monkeypatch.setattr(env_app, "resolve_env_path", lambda: path)
    client = make_client(settings_factory)
    r = client.put("/api/system/settings/env",
                   json={"updates": {"AGENT_REFLECT_ENABLED": "off"}})
    assert r.status_code == 200
    assert "AGENT_REFLECT_ENABLED=false" in path.read_text(encoding="utf-8")


def test_admin_gate_blocks_unauthenticated(settings_factory, tmp_path, monkeypatch) -> None:
    """用户体系开启：无会话访问管理域被拒（PG 可用→401/4011；PG 不可用→403/4031）。

    两种情况都证明 /api/system/settings 前缀受 admin 门禁保护（非公开）。"""
    path = _seed(tmp_path, "CHAT_MODEL=foo\n")
    monkeypatch.setattr(env_app, "resolve_env_path", lambda: path)
    client = make_client(settings_factory, USERS_ENABLED="true")
    r = client.get("/api/system/settings/env")
    assert r.status_code in (401, 403)
    assert r.json()["error_code"] in (4011, 4031)


def test_get_missing_file_does_not_create(settings_factory, tmp_path, monkeypatch) -> None:
    path = tmp_path / ".env"
    monkeypatch.setattr(env_app, "resolve_env_path", lambda: path)
    client = make_client(settings_factory)
    body = client.get("/api/system/settings/env").json()
    assert body["items"]  # 规格仍在
    assert not path.exists()  # 只读不落盘


def test_restart_pending_flag_after_save(settings_factory, tmp_path, monkeypatch) -> None:
    """保存后 GET.restart_pending=true（常驻提示依据）；重启进程=模块重载后才归零。"""
    path = _seed(tmp_path, "CHAT_MODEL=foo\n")
    monkeypatch.setattr(env_app, "resolve_env_path", lambda: path)
    client = make_client(settings_factory)
    assert client.get("/api/system/settings/env").json()["restart_pending"] is False
    r = client.put("/api/system/settings/env", json={"updates": {"CHAT_MODEL": "bar"}})
    assert r.status_code == 200 and r.json()["restart_pending"] is True
    assert client.get("/api/system/settings/env").json()["restart_pending"] is True
    env_app.reset_restart_pending()  # 模拟重启后归零
    assert client.get("/api/system/settings/env").json()["restart_pending"] is False


def test_append_missing_key_preserves_order(tmp_path) -> None:
    """application 层：缺失键追加末尾、既有行顺序不变、含空格值加引号。"""
    path = tmp_path / ".env"
    path.write_text("B=2\nA=1\n", encoding="utf-8")
    env_app.update_env(path, {"CHAT_LABEL": "my label", "POSTGRES_PORT": "5433"})
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "B=2" and lines[1] == "A=1"          # 顺序不变
    assert 'CHAT_LABEL="my label"' in lines                 # 含空格值加引号
    assert any(line == "POSTGRES_PORT=5433" for line in lines)
