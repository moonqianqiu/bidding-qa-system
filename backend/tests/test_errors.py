"""统一错误体契约（docs/01 §3.2）：所有非 2xx 响应同一外壳。M1（B6）起逐错误码补全。"""

from fastapi.testclient import TestClient

from bidqa.errors import safe_error
from bidqa.main import create_app


# ── safe_error（参考库 🟢#34：错误消息不向用户泄露内部地址/凭据）──
def test_safe_error_redacts_url_and_secret() -> None:
    exc = RuntimeError("connect failed for url 'http://127.0.0.1:18888/v1/chat' "
                       "key sk-abcd1234567890abcd")
    out = safe_error(exc)
    assert out.startswith("RuntimeError:")
    assert "127.0.0.1" not in out and "<url>" in out
    assert "1234567890abcd" not in out  # 掩码规则先于 URL 清洗生效


def test_safe_error_type_only_and_truncated() -> None:
    assert safe_error(ValueError("boom"), keep_message=False) == "ValueError"
    long = safe_error(RuntimeError("x" * 500))
    assert len(long) <= 200  # 类型名 + 截断后的消息
    assert safe_error(BoltError("bolt://10.0.0.5:7687 refused")).count("<url>") == 1


class BoltError(Exception):
    pass


def test_not_found_uses_unified_body(settings_factory):
    client = TestClient(create_app(settings_factory()))
    r = client.get("/api/no-such-route")
    assert r.status_code == 404
    body = r.json()
    assert body["error_code"] == 4041
    assert body["message"]
    assert body["trace_id"]
    assert body["detail"] is None


def test_trace_id_unique_per_request(settings_factory):
    client = TestClient(create_app(settings_factory()))
    t1 = client.get("/api/no-such-route").json()["trace_id"]
    t2 = client.get("/api/no-such-route").json()["trace_id"]
    assert t1 != t2


def test_unexpected_error_uses_5001(settings_factory):
    """P1-28：5001（未分类服务端错误）此前零测试。生产端点不应随便抛异常，
    故在真实 app 上临时挂一条只会抛 RuntimeError 的路由，验证全局兜底分支。"""
    app = create_app(settings_factory())

    @app.get("/api/__audit_boom")
    def _boom() -> None:
        raise RuntimeError("audit probe")

    with TestClient(app, raise_server_exceptions=False) as client:
        r = client.get("/api/__audit_boom")
    assert r.status_code == 500
    body = r.json()
    assert body["error_code"] == 5001
    assert body["message"] == "未分类服务端错误"
    assert body["trace_id"]
    assert body["detail"] is None
