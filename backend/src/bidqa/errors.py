"""统一错误码与错误体（docs/01 §3.2）：所有非 2xx 响应使用同一错误体。

错误体：{"error_code": int, "message": str, "trace_id": str, "detail": object|null}
M1（B6）起契约测试覆盖每个错误码至少一例；M0 先落 4041/4011/5001/4001 四条路径。
本模块是各层共用的**纯契约**（v2.2 起不含 FastAPI——处理器在 api/error_handlers.py）。
"""

from __future__ import annotations

import re
import uuid

EC_VALIDATION = 4001  # 参数校验失败（detail 含字段级错误）
EC_UNAUTHORIZED = 4011  # Bearer token 缺失/无效
EC_FORBIDDEN = 4031  # 角色不足/能力被禁（游客访问受限路径、游客开关已关闭）
EC_NOT_FOUND = 4041  # 资源不存在（非法标识一律走这里）
EC_CONFLICT = 4091  # 重复提交（client_msg_id 去重窗口）/ 资源冲突（用户名已存在）
EC_PAYLOAD_TOO_LARGE = 4131  # 上传体积超限
EC_RATE_LIMITED = 4291  # 触发限流（响应带 Retry-After）
EC_INTERNAL = 5001  # 未分类服务端错误
EC_SOURCE_DEGRADED = 5031  # 数据源降级/不可用
EC_JUDGE_FINGERPRINT = 5032  # 判分模型异源校验失败（仅 CLI/函数层，无 HTTP 映射；P1-28）


def error_body(code: int, message: str, detail: object | None = None) -> dict:
    return {
        "error_code": code,
        "message": message,
        "trace_id": uuid.uuid4().hex[:12],
        "detail": detail,
    }


# 端点/内部地址：http(s)/bolt/ws 一律替换成占位符（参考库 🟢#34「错误消息向用户
# 泄露内部地址」）。上游 SDK 的异常文本通常带完整 URL（httpx「for url 'http://…'」、
# Neo4j/psycopg 带 host:port），直接回给前端等于把内网拓扑和网关地址送出去。
_URL_RE = re.compile(r"\b(?:https?|bolt|ws|wss)://[^\s'\")]+", re.IGNORECASE)
_MAX_LEN = 160


def safe_error(exc: BaseException, *, keep_message: bool = True) -> str:
    """面向客户端的异常摘要：**掩码密钥 + 抹掉 URL + 截断**，只留类型名与干净短句。

    日志侧不受影响（obs 侧照旧记录完整栈与 message），本函数只用于响应体。
    `keep_message=False` → 仅返回异常类型名（最保守）。"""
    name = type(exc).__name__
    if not keep_message:
        return name
    from bidqa.obs.logs import mask_secrets  # 延迟导入：errors 是纯契约层，不反向依赖 obs

    text = _URL_RE.sub("<url>", mask_secrets(str(exc))).strip()
    text = " ".join(text.split())[:_MAX_LEN]
    return f"{name}: {text}" if text else name
