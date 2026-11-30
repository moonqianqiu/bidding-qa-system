"use client";

// 控制台·全库会话管理（B12）：属主列 + 标题搜索 + 多选批量删（交互照抄聊天侧栏）
// + 清空空壳两步式（dry_run 预览计数与样例 → 确认执行）。
// 数据来自 /api/system/conversations（admin 旁路），与聊天页可见域三元组无关。

import { useCallback, useEffect, useRef, useState } from "react";
import {
  adminDeleteConversation,
  listAllConversations,
  purgeEmptyConversations,
  type AdminConvRow,
} from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { Overlay } from "./UserAdmin";
import Icon from "@/components/Icon";

const PAGE = 50; // 服务端分页页长（PRD「维护后台」要求分页）

export default function ConversationAdmin() {
  const { t } = useI18n();
  const [rows, setRows] = useState<AdminConvRow[]>([]);
  const [q, setQ] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(false);
  const [selecting, setSelecting] = useState(false);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [confirmBatch, setConfirmBatch] = useState(false);
  const [purgePreview, setPurgePreview] = useState<{ count: number; samples: string[] } | null>(
    null,
  );
  const [purgeResult, setPurgeResult] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const debounce = useRef<ReturnType<typeof setTimeout> | null>(null);
  // 过滤条件走 ref：load 只依赖 setState，避免把三个输入塞进 useCallback 依赖里反复重建
  const filtersRef = useRef({ q: "", from: "", to: "" });
  filtersRef.current = { q: q.trim(), from: dateFrom.trim(), to: dateTo.trim() };

  const load = useCallback(async (nextOffset = 0) => {
    const f = filtersRef.current;
    setLoading(true);
    try {
      const r = await listAllConversations({
        limit: PAGE,
        offset: nextOffset,
        q: f.q,
        dateFrom: f.from || undefined,
        dateTo: f.to || undefined,
      });
      setRows(r.conversations);
      setTotal(r.total ?? r.conversations.length);
      setOffset(nextOffset);
    } catch (err) {
      setNotice(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load(0);
  }, [load]);

  const onSearch = (value: string) => {
    setQ(value);
    if (debounce.current) clearTimeout(debounce.current);
    debounce.current = setTimeout(() => void load(0), 300);
  };

  const toggle = (id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const doBatchRemove = async () => {
    setBusy(true);
    try {
      for (const id of selectedIds) {
        try {
          await adminDeleteConversation(id);
        } catch {
          /* 单条失败不中断批删（与侧栏一致） */
        }
      }
      setSelectedIds(new Set());
      setSelecting(false);
      await load(offset);
    } finally {
      setBusy(false);
      setConfirmBatch(false);
    }
  };

  const previewPurge = async () => {
    setBusy(true);
    setNotice("");
    try {
      const r = await purgeEmptyConversations(true);
      setPurgePreview({ count: r.count ?? 0, samples: r.samples ?? [] });
    } catch (err) {
      setNotice(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const executePurge = async () => {
    setBusy(true);
    try {
      const r = await purgeEmptyConversations(false);
      setPurgeResult(t.purgeDone(r.deleted ?? 0));
      await load(offset);
    } catch (err) {
      setNotice(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
      setPurgePreview(null);
    }
  };

  const ownerLabel = (row: AdminConvRow) =>
    row.owner ?? t.machineDomain;

  const btnGhost =
    "rounded-lg border border-line px-2.5 py-1 text-xs text-dim transition hover:bg-panel-2 hover:text-fg disabled:cursor-not-allowed disabled:opacity-40";

  return (
    <section className="rounded-2xl border border-line bg-panel p-4 shadow-card">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-sm font-semibold text-fg">{t.convAdminTitle}</h3>
        <input
          value={q}
          onChange={(e) => onSearch(e.target.value)}
          placeholder={t.convSearchPlaceholder}
          className="focus-ring min-w-40 flex-1 rounded-xl border border-line bg-panel-2 px-3 py-1.5 text-xs text-fg outline-none placeholder:text-faint"
        />
        <button
          className={`flex items-center gap-1 rounded-xl px-2.5 py-1 text-xs font-medium transition ${
            selecting ? "brand-grad text-white shadow-sm" : "border border-line text-dim hover:bg-panel-2 hover:text-fg"
          }`}
          onClick={() => {
            setSelecting((v) => !v);
            setSelectedIds(new Set());
          }}
        >
          <Icon name="check" size={12} /> {t.convSelect}
        </button>
        <button className={btnGhost} disabled={busy} onClick={previewPurge}>
          {t.purgeEmptyBtn}
        </button>
      </div>

      {/* 时间过滤 + 服务端分页（PRD「维护后台」要求的时间列与分页） */}
      <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-dim">
        <span>{t.convDateRange}</span>
        <input
          type="date"
          value={dateFrom}
          onChange={(e) => {
            setDateFrom(e.target.value);
            void load(0);
          }}
          className="focus-ring rounded-lg border border-line bg-panel-2 px-2 py-1 text-xs text-fg outline-none"
        />
        <span>~</span>
        <input
          type="date"
          value={dateTo}
          onChange={(e) => {
            setDateTo(e.target.value);
            void load(0);
          }}
          className="focus-ring rounded-lg border border-line bg-panel-2 px-2 py-1 text-xs text-fg outline-none"
        />
        {(dateFrom || dateTo) && (
          <button
            className="text-faint hover:text-fg"
            onClick={() => {
              setDateFrom("");
              setDateTo("");
              void load(0);
            }}
          >
            {t.convDateClear}
          </button>
        )}
        <span className="ml-auto flex items-center gap-2">
          <button
            className={btnGhost}
            disabled={loading || offset === 0}
            onClick={() => void load(Math.max(0, offset - PAGE))}
          >
            ‹ {t.convPrevPage}
          </button>
          <span className="tabular-nums text-faint">
            {t.convPageRange(rows.length ? offset + 1 : 0, offset + rows.length, total)}
          </span>
          <button
            className={btnGhost}
            disabled={loading || offset + rows.length >= total}
            onClick={() => void load(offset + PAGE)}
          >
            {t.convNextPage} ›
          </button>
        </span>
      </div>

      {selecting && (
        <div className="mt-2 flex items-center gap-2 rounded-xl border border-line bg-panel-2 px-3 py-1.5 text-xs">
          <span className="text-dim">{t.convSelectedCount(selectedIds.size)}</span>
          <button
            className="text-dim hover:text-fg"
            onClick={() => setSelectedIds(new Set(rows.map((r) => r.id)))}
          >
            {t.convSelectAll}
          </button>
          <button
            className="text-red-600 hover:opacity-80 dark:text-red-300 disabled:opacity-40"
            disabled={selectedIds.size === 0 || busy}
            onClick={() => setConfirmBatch(true)}
          >
            {t.deleteSelected}
          </button>
          <button
            className="ml-auto text-faint hover:text-fg"
            onClick={() => {
              setSelecting(false);
              setSelectedIds(new Set());
            }}
          >
            {t.cancel}
          </button>
        </div>
      )}

      <div className="mt-3 max-h-80 overflow-y-auto">
        {rows.length === 0 && !loading && (
          <p className="py-3 text-center text-xs text-faint">{t.noConvMatch}</p>
        )}
        <ul className="divide-y divide-line/60 text-xs">
          {rows.map((row) => (
            <li
              key={row.id}
              className="flex items-center gap-2 py-1.5"
              onClick={() => selecting && toggle(row.id)}
              role={selecting ? "button" : undefined}
            >
              {selecting && (
                <span className="flex w-4 justify-center text-accent">
                  {selectedIds.has(row.id) ? <Icon name="check" size={13} strokeWidth={2.6} /> : <span className="h-3 w-3 rounded border border-line-strong" />}
                </span>
              )}
              <span className="min-w-0 flex-1 truncate text-fg" title={row.title}>
                {row.title}
              </span>
              {!row.has_reply && (
                <span className="rounded bg-amber-500/10 px-1.5 py-0.5 text-amber-600 dark:text-amber-300">
                  {t.noReplyBadge}
                </span>
              )}
              <span className="shrink-0 rounded-md bg-panel-2 px-1.5 py-0.5 text-faint">
                {ownerLabel(row)}
              </span>
              {/* 维护结果列（PRD 原文）：该会话收到的 👍/👎 数；0 是真实值（无人评过） */}
              <span
                className={`w-16 shrink-0 text-right tabular-nums ${
                  row.feedback_down > 0 ? "text-amber-600 dark:text-amber-300" : "text-faint"
                }`}
                title={t.convFeedbackCol}
              >
                👍{row.feedback_up} 👎{row.feedback_down}
              </span>
              <span className="w-32 shrink-0 text-right text-faint">
                {new Date(row.updated_at).toLocaleString()}
              </span>
            </li>
          ))}
        </ul>
      </div>
      {(notice || purgeResult) && (
        <p className="mt-2 text-xs text-dim">
          {purgeResult || notice}
        </p>
      )}

      {confirmBatch && (
        <Overlay onClose={() => setConfirmBatch(false)} title={t.batchDeleteConvTitle}>
          <p className="text-xs leading-5 text-dim">{t.batchDeleteConvBody(selectedIds.size)}</p>
          <div className="mt-4 flex justify-end gap-2">
            <button onClick={() => setConfirmBatch(false)} className={btnGhost}>
              {t.cancel}
            </button>
            <button
              disabled={busy}
              onClick={doBatchRemove}
              className="rounded-lg bg-red-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-red-500 dark:bg-red-800 dark:hover:bg-red-700"
            >
              {t.deleteSelected}
            </button>
          </div>
        </Overlay>
      )}

      {purgePreview && (
        <Overlay onClose={() => setPurgePreview(null)} title={t.purgePreviewTitle}>
          <p className="text-xs leading-5 text-dim">{t.purgePreviewCount(purgePreview.count)}</p>
          <ul className="mt-2 max-h-40 overflow-y-auto rounded-lg border border-line bg-panel p-2 text-xs text-dim">
            {purgePreview.samples.map((s, i) => (
              <li key={i} className="truncate py-0.5">
                · {s}
              </li>
            ))}
          </ul>
          <div className="mt-4 flex justify-end gap-2">
            <button onClick={() => setPurgePreview(null)} className={btnGhost}>
              {t.cancel}
            </button>
            <button
              disabled={busy || purgePreview.count === 0}
              onClick={executePurge}
              className="rounded-lg bg-red-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-red-500 dark:bg-red-800 dark:hover:bg-red-700 disabled:opacity-40"
            >
              {t.purgeExecuteBtn}
            </button>
          </div>
        </Overlay>
      )}
    </section>
  );
}
