"""高级设置：.env 的表单化读写（admin-only）。

设计约束（docs/01 §3.1 / §5；AGENTS 跨层硬约束）：
- **绝不回传密钥明文**：GET 只给 `is_set` 布尔；PUT 密钥字段留空 = 不修改。
- **只允许白名单键**：未知键一律拒绝（4001），杜绝借编辑接口写任意变量。
- **保留原文件结构**：行级替换只改目标键（保留注释/顺序），临时文件 + 原子改名，
  写前备份 `.env.bak`（原子写=硬约束 10）。
- **不自动重启**：get_settings / build_chat / DB 连接都是启动期缓存，改动一律
  「需重启生效」，由调用方提示用户手动重启（用户已拍板）。
- 敏感值不进日志：本模块不打印任何值，只回键名与成败。

分层：application 层不 import FastAPI，可脱离 HTTP 单测；http 适配见
api/system/env_settings.py。
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any

from dotenv import dotenv_values

# ── 字段规格 ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Field:
    key: str
    group: str
    kind: str            # str | int | float | bool | secret
    optional: bool = False


# 固定分组顺序（前端按此渲染顺序）
GROUPS: tuple[str, ...] = (
    "chat", "vision", "ocr", "judge", "embedding", "rerank",
    "qdrant", "neo4j", "postgres", "web", "agent", "users", "api", "subject", "ingest",
)

_FIELDS: tuple[Field, ...] = (
    # 主模型槽位
    Field("CHAT_BASE_URL", "chat", "str"),
    Field("CHAT_API_KEY", "chat", "secret"),
    Field("CHAT_MODEL", "chat", "str"),
    Field("CHAT_LABEL", "chat", "str"),
    Field("CHAT_MAX_TOKENS", "chat", "int", optional=True),
    Field("CHAT_FILE_MAX_MB", "chat", "int"),
    Field("CHAT_FILE_MAX_PAGES", "chat", "int"),
    Field("CHAT_FILE_MAX_CHARS", "chat", "int"),
    Field("CHAT_FILE_OCR_MAX_PAGES", "chat", "int"),
    Field("CHAT_FILE_PARSE_TIMEOUT_SECONDS", "chat", "int"),
    Field("CHAT_PROFILES", "chat", "str"),
    # 视觉 / OCR
    Field("VISION_BASE_URL", "vision", "str"),
    Field("VISION_API_KEY", "vision", "secret"),
    Field("VISION_MODEL", "vision", "str"),
    Field("OCR_BASE_URL", "ocr", "str"),
    Field("OCR_API_KEY", "ocr", "secret"),
    Field("OCR_MODEL", "ocr", "str"),
    # 判分槽位
    Field("JUDGE_BASE_URL", "judge", "str"),
    Field("JUDGE_API_KEY", "judge", "secret"),
    Field("JUDGE_MODEL", "judge", "str"),
    # 嵌入 / 重排
    Field("EMBEDDING_BASE_URL", "embedding", "str"),
    Field("EMBEDDING_API_KEY", "embedding", "secret"),
    Field("EMBEDDING_MODEL", "embedding", "str"),
    Field("RERANK_BASE_URL", "rerank", "str"),
    Field("RERANK_API_KEY", "rerank", "secret"),
    Field("RERANK_MODEL", "rerank", "str"),
    # 向量库
    Field("QDRANT_URL", "qdrant", "str"),
    Field("QDRANT_COLLECTION", "qdrant", "str"),
    Field("QDRANT_API_KEY", "qdrant", "secret"),
    # 图库
    Field("NEO4J_URI", "neo4j", "str"),
    Field("NEO4J_USER", "neo4j", "str"),
    Field("NEO4J_PASSWORD", "neo4j", "secret"),
    # 业务库
    Field("POSTGRES_HOST", "postgres", "str"),
    Field("POSTGRES_PORT", "postgres", "int"),
    Field("POSTGRES_DB", "postgres", "str"),
    Field("POSTGRES_USER", "postgres", "str"),
    Field("POSTGRES_PASSWORD", "postgres", "secret"),
    # 联网 / PDF
    Field("WEB_SEARCH_PROVIDERS", "web", "str"),
    Field("TAVILY_API_KEY", "web", "secret"),
    Field("EXA_API_KEY", "web", "secret"),
    Field("MINERU_API_KEY", "web", "secret"),
    # Agent 行为开关 / 在线评测
    Field("AGENT_PLAN_ENABLED", "agent", "bool"),
    Field("AGENT_REFLECT_ENABLED", "agent", "bool"),
    Field("ONLINE_EVAL_ENABLED", "agent", "bool"),
    Field("ONLINE_EVAL_SAMPLE_RATE", "agent", "float"),
    # 用户体系
    Field("USERS_ENABLED", "users", "bool"),
    Field("SESSION_TTL_HOURS", "users", "int"),
    Field("GUEST_RATE_LIMIT", "users", "int"),
    # 接口 / 跨域
    Field("API_CORS_ORIGINS", "api", "str"),
    Field("API_AUTH_TOKEN", "api", "secret"),
    # 数据加工批量通道
    Field("SUBJECT_BATCH_BASE_URL", "subject", "str"),
    Field("SUBJECT_BATCH_API_KEY", "subject", "secret"),
    Field("SUBJECT_BATCH_MODEL", "subject", "str"),
    # 数据入库 Web（admin-only）
    Field("INGEST_WEB_ENABLED", "ingest", "bool"),
    Field("INGEST_MAX_UPLOAD_MB", "ingest", "int"),
    Field("PDF_OCR_MAX_PAGES", "ingest", "int"),
)

_KEY_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")
_PROFILE_NAME_RE = re.compile(r"^[A-Za-z0-9_]+$")

# 进程内「已保存但尚未重启」标记：写入成功后置真，**重启进程即归零**（模块重载），
# 前端据此显示顶部常驻提示。单进程约定（docs/01 §6）。
_restart_pending = False


def restart_pending() -> bool:
    return _restart_pending


def reset_restart_pending() -> None:
    """测试隔离口：清空进程内重启标记。"""
    global _restart_pending
    _restart_pending = False


class EnvUpdateError(ValueError):
    """校验失败：携带字段级错误（API 层映射 400/4001）。"""

    def __init__(self, errors: list[dict[str, str]]):
        self.errors = errors
        super().__init__("配置校验失败")


# ── 路径 ────────────────────────────────────────────────────────────────────


def resolve_env_path() -> Path:
    """解析 .env 位置：`BIDQA_ENV_FILE` 覆盖（测试用）/ 否则 `cwd/.env`。

    pydantic-settings 的 env_file=".env" 相对 cwd；后端由 `bidqa serve` 在 backend/
    启动，故 cwd/.env 即 backend/.env。
    """
    override = os.environ.get("BIDQA_ENV_FILE", "").strip()
    return Path(override) if override else Path.cwd() / ".env"


# ── 读取 ────────────────────────────────────────────────────────────────────


def _load(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    try:
        raw = dotenv_values(path)
    except Exception:
        return {}
    return {k: v for k, v in raw.items() if isinstance(v, str)}


def _profile_names(parsed: dict[str, str]) -> list[str]:
    raw = parsed.get("CHAT_PROFILES") or os.environ.get("CHAT_PROFILES", "")
    names = [p.strip() for p in raw.split(",") if p.strip()]
    return [n for n in dict.fromkeys(names) if _PROFILE_NAME_RE.match(n)]


def _profile_fields(names: list[str]) -> tuple[Field, ...]:
    out: list[Field] = []
    for name in names:
        up = name.upper()
        group = f"profile:{name}"
        out += [
            Field(f"CHAT_{up}_BASE_URL", group, "str"),
            Field(f"CHAT_{up}_API_KEY", group, "secret"),
            Field(f"CHAT_{up}_MODEL", group, "str"),
            Field(f"CHAT_{up}_LABEL", group, "str"),
        ]
    return tuple(out)


def _all_fields(parsed: dict[str, str]) -> tuple[Field, ...]:
    return _FIELDS + _profile_fields(_profile_names(parsed))


def read_env(path: Path | None = None) -> dict[str, Any]:
    """返回可编辑项（密钥仅 is_set，绝不含明文）+ 分组信息。"""
    path = path or resolve_env_path()
    parsed = _load(path)
    items: list[dict[str, Any]] = []
    for f in _all_fields(parsed):
        raw = parsed.get(f.key, "")
        is_set = bool((raw or "").strip())
        item: dict[str, Any] = {
            "key": f.key,
            "group": f.group,
            "kind": f.kind,
            "optional": f.optional,
            "is_set": is_set,
            "requires_restart": True,
        }
        if f.kind != "secret":            # 非密钥才回值；密钥只回 is_set
            item["value"] = raw
        items.append(item)

    groups: list[dict[str, Any]] = [{"id": g} for g in GROUPS]
    for name in _profile_names(parsed):
        groups.append({"id": f"profile:{name}", "profile": name})
    return {
        "groups": groups,
        "items": items,
        "env_file": path.name,
        "restart_required_after_save": True,
        # true=本进程内已有保存过但未重启生效的改动（重启后端后自动归零）
        "restart_pending": _restart_pending,
    }


# ── 写入 ────────────────────────────────────────────────────────────────────


def _validate(f: Field, raw: Any) -> str:
    """按字段类型归一；非法抛 ValueError(短句)。"""
    val = "" if raw is None else str(raw)
    if f.kind == "secret":
        return val
    if f.kind == "str":
        return val
    if f.kind == "bool":
        low = val.strip().lower()
        if low in ("true", "1", "yes", "on", "是"):
            return "true"
        if low in ("false", "0", "no", "off", "否"):
            return "false"
        raise ValueError("需为 true/false")
    if f.kind in ("int", "float"):
        text = val.strip()
        if text == "":
            if f.optional:
                return ""
            raise ValueError("不可为空")
        try:
            (int(text) if f.kind == "int" else float(text))
        except ValueError:
            raise ValueError("需为数字") from None
        return text
    raise ValueError("未知类型")


def _fmt_value(value: str) -> str:
    """写入 .env 的值格式化：含空白/引号/# 时加双引号转义。"""
    if value == "":
        return ""
    if re.search(r"[\s#\"']", value):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def _atomic_write(path: Path, text: str) -> None:
    """原子写：先备份 .env.bak，再临时文件 + os.replace。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        try:
            shutil.copy2(path, path.with_name(path.name + ".bak"))
        except OSError:
            pass
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".",
                               suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def _apply(path: Path, changes: dict[str, str]) -> None:
    """行级替换：只改目标键所在行，保留其余行（含注释/顺序）；缺失键追加末尾。"""
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    lines = text.splitlines(keepends=True)
    seen: set[str] = set()
    out: list[str] = []
    for line in lines:
        m = _KEY_RE.match(line)
        if m and m.group(1) in changes:
            key = m.group(1)
            seen.add(key)
            prefix = "export " if line.lstrip().startswith("export ") else ""
            nl = "\n" if line.endswith("\n") else ""
            out.append(f"{prefix}{key}={_fmt_value(changes[key])}{nl}")
        else:
            out.append(line)
    missing = [k for k in changes if k not in seen]
    if missing:
        if out and not out[-1].endswith("\n"):
            out[-1] = out[-1] + "\n"
        for key in missing:
            out.append(f"{key}={_fmt_value(changes[key])}\n")
    _atomic_write(path, "".join(out))


def update_env(path: Path, updates: dict[str, Any]) -> dict[str, Any]:
    """校验 + 写入白名单键。密钥留空=不修改；返回 applied / needs_restart。"""
    global _restart_pending
    path = path or resolve_env_path()
    parsed = _load(path)
    # 允许动态 profile 键：若本次改了 CHAT_PROFILES，按新名册扩充白名单
    names = _profile_names(parsed)
    if "CHAT_PROFILES" in updates:
        candidate = _profile_names({"CHAT_PROFILES": str(updates.get("CHAT_PROFILES") or "")})
        names = list(dict.fromkeys([*names, *candidate]))
    allowed = {f.key: f for f in (_FIELDS + _profile_fields(names))}

    errors: list[dict[str, str]] = []
    changes: dict[str, str] = {}
    for key, raw in (updates or {}).items():
        f = allowed.get(key)
        if f is None:
            errors.append({"field": key, "message": "不允许编辑的键"})
            continue
        if isinstance(raw, (dict, list)):
            errors.append({"field": key, "message": "值类型非法"})
            continue
        if f.kind == "secret":
            val = "" if raw is None else str(raw)
            if val.strip() == "":        # 留空 = 保持原值（不修改）
                continue
            changes[key] = val
            continue
        try:
            changes[key] = _validate(f, raw)
        except ValueError as exc:
            errors.append({"field": key, "message": str(exc)})

    if errors:
        raise EnvUpdateError(errors)
    if changes:
        _apply(path, changes)
        _restart_pending = True  # 标记「待重启」，GET 回传给前端做常驻提示
    return {
        "applied": sorted(changes),
        "needs_restart": sorted(changes),
        "restart_required": bool(changes),
        "restart_pending": _restart_pending,
    }
