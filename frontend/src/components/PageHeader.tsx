"use client";

// 二级页统一页头：品牌色图标 + 标题 + 副标题 + 返回链接 + 右侧操作。
// 让看板/图谱/控制台/评测共用同一视觉节奏。

import type { ReactNode } from "react";
import Icon, { type IconName } from "./Icon";

export default function PageHeader({
  icon,
  title,
  subtitle,
  backHref = "/",
  backLabel,
  actions,
}: {
  icon: IconName;
  title: string;
  subtitle?: string;
  backHref?: string;
  backLabel?: string;
  actions?: ReactNode;
}) {
  return (
    <header className="mb-5 flex flex-wrap items-center gap-3">
      <span className="brand-grad flex h-10 w-10 shrink-0 items-center justify-center rounded-xl text-white shadow-card">
        <Icon name={icon} size={20} />
      </span>
      <div className="min-w-0">
        <h1 className="text-lg font-semibold tracking-tight text-fg">{title}</h1>
        {subtitle && <p className="mt-0.5 text-[11px] text-faint">{subtitle}</p>}
      </div>
      <div className="ml-auto flex items-center gap-2">
        {actions}
        <a
          href={backHref}
          className="flex items-center gap-1 rounded-xl border border-line px-3 py-1.5 text-xs font-medium text-dim transition hover:border-accent/40 hover:bg-accent-soft hover:text-accent"
        >
          <Icon name="arrow-left" size={13} />
          {backLabel}
        </a>
      </div>
    </header>
  );
}
