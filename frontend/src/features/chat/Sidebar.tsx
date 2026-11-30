"use client";

// 会话侧栏（A1/A2/A13/WP4 + 批量清理）：列表/搜索/多选条/重命名行——纯展示件。

import { useI18n } from "@/lib/i18n";
import type { AuthUser } from "@/lib/auth";
import type { Conversation } from "@/lib/types";
import UserBox from "@/features/chat/UserBox";
import Icon from "@/components/Icon";

interface Props {
  authUser: AuthUser | null;
  canExport: boolean;
  onOpenSettings: () => void;
  onExport: () => void;
  onLogout: () => void;
  activeId: string | null;
  searchText: string;
  filteredConvos: Conversation[];
  selecting: boolean;
  selectedIds: Set<string>;
  renamingId: string | null;
  renameText: string;
  onNewChat: () => void;
  onToggleSelect: () => void;
  onSearch: (v: string) => void;
  onSelectAll: () => void;
  onDeleteSelected: () => void;
  onExitSelect: () => void;
  onOpen: (id: string) => void;
  onToggleSelectRow: (id: string) => void;
  onRenameStart: (c: Conversation) => void;
  onRenameText: (v: string) => void;
  onRenameCommit: () => void;
  onRenameCancel: () => void;
  onDeleteAsk: (c: Conversation) => void;
}

export default function Sidebar(p: Props) {
  const { t } = useI18n();
  return (
    <aside className="hidden w-[272px] shrink-0 flex-col border-r border-line bg-panel md:flex">
      {/* 新建 + 多选（顶部唯一入口，不再展示应用名/状态） */}
      <div className="mx-3 flex gap-1.5 pt-4">
        <button
          onClick={p.onNewChat}
          className="brand-grad flex flex-1 items-center justify-center gap-1.5 rounded-xl py-2 text-[13px] font-medium text-white shadow-card transition hover:brightness-110 active:brightness-95"
        >
          <Icon name="plus" size={16} strokeWidth={2} />
          {t.newChatBtn.replace(/^＋\s*/, "")}
        </button>
        <button
          onClick={p.onToggleSelect}
          title={t.multiSelect}
          aria-label={t.multiSelect}
          className={`flex w-9 items-center justify-center rounded-xl border transition ${
            p.selecting
              ? "border-accent/40 bg-accent-soft text-accent"
              : "border-line text-dim hover:border-line-strong hover:text-fg"
          }`}
        >
          <Icon name="check" size={16} />
        </button>
      </div>

      {/* A13 会话搜索 */}
      <div className="relative mx-3 mt-2.5">
        <Icon name="search" size={15} className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-faint" />
        <input
          value={p.searchText}
          onChange={(e) => p.onSearch(e.target.value)}
          placeholder={t.searchConvos}
          className="focus-ring w-full rounded-xl border border-line bg-panel-2 py-1.5 pl-8 pr-2.5 text-[12px] text-fg outline-none placeholder:text-faint"
        />
      </div>

      {/* 多选模式操作条 */}
      {p.selecting && (
        <div className="mx-3 mt-2 flex items-center justify-between gap-1 rounded-xl border border-line bg-panel-2 px-2.5 py-1.5 text-[11px]">
          <span className="shrink-0 text-dim">{t.selectedCount(p.selectedIds.size)}</span>
          <span className="flex shrink-0 items-center gap-2.5">
            <button onClick={p.onSelectAll} className="text-accent hover:opacity-80">
              {t.selectAll}
            </button>
            <button
              onClick={p.onDeleteSelected}
              disabled={p.selectedIds.size === 0}
              className="text-danger hover:opacity-80 disabled:opacity-40"
            >
              {t.deleteSelected}
            </button>
            <button onClick={p.onExitSelect} className="text-faint hover:text-fg">
              {t.cancel}
            </button>
          </span>
        </div>
      )}

      {/* 会话列表 */}
      <div className="scroll-slim mt-2 flex-1 space-y-0.5 overflow-y-auto px-2 pb-3">
        {p.filteredConvos.length === 0 && (
          <p className="px-3 py-6 text-center text-xs text-faint">{t.noConvMatch}</p>
        )}
        {p.filteredConvos.map((c) => (
          <ConversationRow key={c.id} c={c} p={p} />
        ))}
      </div>

      <UserBox
        authUser={p.authUser}
        canExport={p.canExport}
        onOpenSettings={p.onOpenSettings}
        onExport={p.onExport}
        onLogout={p.onLogout}
      />
    </aside>
  );
}

function ConversationRow({ c, p }: { c: Conversation; p: Props }) {
  const { t } = useI18n();
  const renaming = p.renamingId === c.id;
  const active = c.id === p.activeId;
  const selected = p.selectedIds.has(c.id);
  return (
    <div
      className={`group relative flex cursor-pointer items-center gap-2 rounded-xl px-2.5 py-2 text-[12.5px] transition-colors ${
        p.selecting
          ? selected
            ? "bg-accent-soft text-fg"
            : "text-dim hover:bg-panel-2"
          : active
            ? "bg-accent-soft font-medium text-fg"
            : "text-dim hover:bg-panel-2 hover:text-fg"
      }`}
      onClick={() => (p.selecting ? p.onToggleSelectRow(c.id) : p.onOpen(c.id))}
    >
      {active && !p.selecting && (
        <span className="absolute left-0 top-1/2 h-4 w-0.5 -translate-y-1/2 rounded-full bg-accent" />
      )}
      {p.selecting ? (
        <span
          className={`flex h-4 w-4 shrink-0 items-center justify-center rounded-md border text-[10px] leading-none ${
            selected ? "border-accent bg-accent text-white" : "border-line-strong text-transparent"
          }`}
        >
          <Icon name="check" size={11} strokeWidth={3} />
        </span>
      ) : (
        <span className="flex w-4 shrink-0 justify-center">
          {active ? (
            <Icon name="message" size={14} className="text-accent" />
          ) : (
            <span className="h-1.5 w-1.5 rounded-full bg-line-strong transition-colors group-hover:bg-faint" />
          )}
        </span>
      )}
      {renaming ? (
        <input
          autoFocus
          className="min-w-0 flex-1 rounded-md border border-line bg-panel px-1.5 py-0.5 text-xs text-fg outline-none"
          value={p.renameText}
          placeholder={t.renamePlaceholder}
          onClick={(e) => e.stopPropagation()}
          onChange={(e) => p.onRenameText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") p.onRenameCommit();
            if (e.key === "Escape") p.onRenameCancel();
          }}
          onBlur={p.onRenameCommit}
        />
      ) : (
        <span className="min-w-0 flex-1 truncate">{c.title === "新会话" ? t.newChat : c.title}</span>
      )}
      {!p.selecting && !renaming && (
        <button
          className="hidden shrink-0 text-faint hover:text-fg group-hover:block"
          title={t.rename}
          aria-label={t.rename}
          onClick={(e) => {
            e.stopPropagation();
            p.onRenameStart(c);
          }}
        >
          <Icon name="pencil" size={13} />
        </button>
      )}
      {!p.selecting && !renaming && (
        <button
          className="hidden shrink-0 text-faint hover:text-danger group-hover:block"
          title={t.deleteConvTitle}
          aria-label={t.deleteConvTitle}
          onClick={(e) => {
            e.stopPropagation();
            p.onDeleteAsk(c);
          }}
        >
          <Icon name="trash" size={13} />
        </button>
      )}
    </div>
  );
}
