"""doctor 子命令：配置体检 + 能力摘要 + 语料覆盖度 + 用户体系态。

取不到的数值记「不可用」绝不记 0（跨层硬约束）；默认口令告警一次性提醒。
"""

from __future__ import annotations

from typing import Any


def cmd_doctor(_args, settings: Any) -> int:
    missing = settings.missing_core()
    if missing:
        print("核心配置缺失: " + ", ".join(missing))
        print("→ 复制 backend/.env.example 为 backend/.env 并填写三槽位")
        return 1
    caps = {
        "vision": settings.has_vision,
        "judge": settings.has_judge, "embedding": settings.has_embedding,
        "rerank": settings.has_rerank, "neo4j": settings.has_neo4j,
        "postgres": settings.has_postgres, "web_search": settings.has_web_search,
        "pdf_api": settings.has_pdf_api, "subject_batch": settings.has_subject_batch,
    }
    print("核心配置 OK")
    print("鉴权模式:", "token" if settings.auth_enabled else "dev（未配置 API_AUTH_TOKEN，放行）")
    for name, ok in caps.items():
        print(f"  {name:<10} {'就绪' if ok else '降级（未配置）'}")
    # 语料覆盖度：库里到底有哪几类 source_type（失败记「不可用」，绝不记 0）
    try:
        from bidqa.database.factory import build_repo
        dist = build_repo().source_type_counts()
        print(f"  source_type 分布: {dist or '（无数据）'}")
    except Exception:
        print("  source_type 分布: 不可用")
    # 用户体系态（docs/01 §3.1）：开关/用户数/游客开关/默认口令警告
    if not settings.USERS_ENABLED:
        print("用户体系: 关（USERS_ENABLED=false，单机 token 模式）")
        return 0
    try:
        from bidqa.auth.factory import build_users_store
        store = build_users_store()
    except Exception:
        store = None
    if store is None:
        print("  用户体系  降级（PG 不可用，登录不可用）")
        return 0
    try:
        n_users = store.count_users()
        guest = "开" if store.guest_enabled() else "关"
        print(f"  用户体系  就绪（users={n_users}，游客开关={guest}，会话 TTL={settings.SESSION_TTL_HOURS}h）")
        names = {u["username"] for u in store.list_users()}
        if settings.ADMIN_USERNAME in names:
            # 种子指纹比对（2026-11-27 P1-5）：哈希对哈希，**源码里不再持有默认口令明文**。
            # 三态必须分开呈现——None 是「判不了」，绝不能当成「没问题」。
            hint = "`uv run bidqa user reset admin --password <新口令>`"
            seeded = store.is_seed_password(settings.ADMIN_USERNAME)
            if seeded is True:
                print("  ⚠ 管理员账号仍在用「种子口令」（首次建库写入的那个，通常即公开默认值；"
                      f"任何非纯本机场景必须改）：{hint}")
            elif seeded is None:
                print("  ? 无法判定管理员口令是否为种子口令（库内无 admin_seed_hash 指纹，"
                      f"旧库特性）：建议执行一次 {hint}")
    except Exception as exc:
        print(f"  用户体系  异常（{type(exc).__name__}: {exc}）")
    return 0
