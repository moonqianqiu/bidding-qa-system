"use client";

// 登录页（docs/01 §3.1 用户体系）：账号密码登录 / 游客进入（运行时开关关闭时隐藏）。
// users_enabled=false（单机 token 模式）→ 直接进主页；已有会话 → 直接进主页。
// 凭据错误就地展示（jfetch 在 /login 不做 401 跳转，见 api.ts）。

import { useEffect, useState } from "react";
import { clearAuth, getToken, setAuth, type AuthUser } from "@/lib/auth";
import { getMe, jfetch, login, loginGuest, type SessionResponse } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import Icon from "@/components/Icon";

export default function LoginPage() {
  const { t } = useI18n();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [guestOn, setGuestOn] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (getToken()) {
      window.location.assign("/"); // 已登录（含游客）直接进
      return;
    }
    getMe()
      .then((m) => {
        if (!m.users_enabled) window.location.assign("/"); // 单机 token 模式无登录概念
        else setGuestOn(m.guest_enabled);
      })
      .catch(() => setError(t.loginFailed));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const go = (session: SessionResponse) => {
    setAuth(session.token, { username: session.username, role: session.role });
    window.location.assign("/");
  };

  const submit = async (e?: React.FormEvent) => {
    e?.preventDefault();
    if (busy || !username.trim() || !password) return;
    setBusy(true);
    setError("");
    try {
      go(await login(username.trim(), password));
    } catch (err) {
      setError((err as Error).message || t.loginFailed);
      setBusy(false);
    }
  };

  const guest = async () => {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      go(await loginGuest());
    } catch (err) {
      setError((err as Error).message || t.loginFailed);
      setBusy(false);
    }
  };

  const inputCls =
    "focus-ring mt-1.5 w-full rounded-xl border border-line bg-panel-2 px-3 py-2.5 text-sm text-fg outline-none placeholder:text-faint transition focus:border-accent/50";

  return (
    <main className="relative flex min-h-dvh items-center justify-center overflow-hidden bg-canvas px-4 text-fg">
      {/* 背景装饰光晕 */}
      <div className="pointer-events-none absolute -top-32 left-1/2 h-72 w-72 -translate-x-1/2 rounded-full bg-accent/20 blur-3xl" />
      <div className="pointer-events-none absolute -bottom-24 right-1/4 h-64 w-64 rounded-full bg-accent-2/15 blur-3xl" />

      <div className="relative w-full max-w-sm rounded-2xl border border-line bg-panel p-7 shadow-pop">
        <div className="flex flex-col items-center text-center">
          <span className="brand-grad mb-3 flex h-12 w-12 items-center justify-center rounded-2xl text-white shadow-card">
            <Icon name="sparkles" size={24} />
          </span>
          <h1 className="text-lg font-semibold tracking-tight">{t.loginTitle}</h1>
          <p className="mt-0.5 text-xs text-faint">{t.loginSub}</p>
        </div>

        <form className="mt-6 space-y-3" onSubmit={submit}>
          <label className="block text-xs font-medium text-dim">
            {t.loginUsername}
            <input
              autoFocus
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              className={inputCls}
            />
          </label>
          <label className="block text-xs font-medium text-dim">
            {t.loginPassword}
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className={inputCls}
            />
          </label>
          {error && (
            <p className="flex items-start gap-1.5 rounded-xl border border-danger/30 bg-danger/10 px-3 py-2 text-xs text-danger">
              <Icon name="alert" size={13} className="mt-0.5 shrink-0" />
              <span>{t.loginFailed}：{error}</span>
            </p>
          )}
          <button
            type="submit"
            disabled={busy || !username.trim() || !password}
            className="brand-grad mt-1 w-full rounded-xl px-3 py-2.5 text-sm font-medium text-white shadow-card transition hover:brightness-110 disabled:opacity-40"
          >
            {t.loginSubmit}
          </button>
        </form>
        {guestOn && (
          <>
            <div className="my-4 flex items-center gap-2 text-[10px] text-faint">
              <span className="h-px flex-1 bg-line" />or<span className="h-px flex-1 bg-line" />
            </div>
            <button
              onClick={guest}
              disabled={busy}
              className="w-full rounded-xl border border-line px-3 py-2.5 text-sm font-medium text-dim transition hover:border-accent/40 hover:bg-accent-soft hover:text-accent disabled:opacity-40"
            >
              {t.guestEnter}
            </button>
          </>
        )}
      </div>
    </main>
  );
}
