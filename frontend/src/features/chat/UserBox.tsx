"use client";

// 侧栏底部用户区：默认只显示一个用户入口（头像+名字）。
// 点击后向上弹出菜单，承载 导出/数据看板/图谱关系/控制台/设置/高级设置/退出登录。
// 权限：导出=非游客；数据看板/图谱关系/控制台/高级设置=仅管理员；设置全员可见。

import { useEffect, useRef, useState } from "react";
import { useI18n } from "@/lib/i18n";
import type { AuthUser } from "@/lib/auth";
import Icon, { type IconName } from "@/components/Icon";

interface Props {
  authUser: AuthUser | null;
  canExport: boolean;
  onOpenSettings: () => void;
  onExport: () => void;
  onLogout: () => void;
}

function MenuItem({
  icon, label, href, onClick, disabled, tone,
}: {
  icon: IconName;
  label: string;
  href?: string;
  onClick: () => void;
  disabled?: boolean;
  tone?: "danger";
}) {
  const cls = `flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-[12.5px] transition ${
    tone === "danger"
      ? "text-danger hover:bg-danger/10"
      : "text-dim hover:bg-panel-2 hover:text-fg"
  } disabled:cursor-not-allowed disabled:opacity-40`;
  const inner = (
    <>
      <Icon name={icon} size={15} className={tone === "danger" ? "" : "text-faint"} />
      {label}
    </>
  );
  if (href) {
    return (
      <a href={href} role="menuitem" className={cls} onClick={onClick}>
        {inner}
      </a>
    );
  }
  return (
    <button role="menuitem" className={cls} disabled={disabled} onClick={onClick}>
      {inner}
    </button>
  );
}

export default function UserBox(p: Props) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const isGuest = p.authUser?.role === "guest";
  const isAdmin = p.authUser?.role === "admin";
  const initial = (p.authUser?.username || "?").slice(0, 1).toUpperCase();
  const close = () => setOpen(false);

  return (
    <div ref={ref} className="relative border-t border-line/80 p-2.5">
      {open && (
        <div
          role="menu"
          className="absolute bottom-full left-2.5 right-2.5 z-40 mb-1.5 overflow-hidden rounded-xl border border-line bg-panel p-1 shadow-pop"
        >
          {!isGuest && (
            <MenuItem
              icon="download"
              label={t.exportChat}
              disabled={!p.canExport}
              onClick={() => { close(); p.onExport(); }}
            />
          )}
          {isAdmin && (
            <MenuItem icon="dashboard" label={t.dashboardTitle} href="/dashboard" onClick={close} />
          )}
          {isAdmin && (
            <MenuItem icon="graph" label={t.graphTitle} href="/graph" onClick={close} />
          )}
          {isAdmin && (
            <MenuItem icon="console" label={t.consoleTitle} href="/console" onClick={close} />
          )}
          <MenuItem
            icon="settings"
            label={t.settings}
            onClick={() => { close(); p.onOpenSettings(); }}
          />
          {isAdmin && (
            <MenuItem icon="sliders" label={t.advancedSettings} href="/system" onClick={close} />
          )}
          {isAdmin && (
            <MenuItem icon="database" label={t.ingestTitle} href="/system/ingest" onClick={close} />
          )}
          <div className="my-1 h-px bg-line" />
          <MenuItem
            icon="logout"
            label={t.logout}
            tone="danger"
            onClick={() => { close(); p.onLogout(); }}
          />
        </div>
      )}

      <button
        onClick={() => setOpen((v) => !v)}
        aria-haspopup="menu"
        aria-expanded={open}
        className="flex w-full items-center gap-2 rounded-xl border border-line bg-panel-2 px-2 py-1.5 text-left transition hover:border-line-strong"
      >
        <span className="brand-grad flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-[11px] font-semibold text-white">
          {initial}
        </span>
        <span className="flex min-w-0 flex-1 items-center gap-1.5">
          <span className="truncate text-[12px] font-medium text-fg">{p.authUser?.username}</span>
          {isGuest && (
            <span className="shrink-0 rounded-md bg-warn/15 px-1.5 py-0.5 text-[9px] font-medium text-warn">
              {t.guestBadge}
            </span>
          )}
          {isAdmin && (
            <span className="shrink-0 rounded-md bg-accent-soft px-1.5 py-0.5 text-[9px] font-medium text-accent">
              admin
            </span>
          )}
        </span>
        <Icon
          name="chevron-down"
          size={14}
          className={`shrink-0 text-faint transition-transform ${open ? "rotate-180" : ""}`}
        />
      </button>
    </div>
  );
}
