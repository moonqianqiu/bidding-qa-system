"use client";

// 任务审计报表（admin-only）：操作人 / 耗时 / 结果摘要 + CSV 导出。
// 数据来自 /api/system/ingest/audit（由 job 记录派生，操作人由创建请求身份写入）。

import { useCallback, useEffect, useState } from "react";
import PageHeader from "@/components/PageHeader";
import Icon from "@/components/Icon";
import {
  ApiError, downloadIngestAuditCsv, getIngestAudit, type IngestAuditRow,
} from "@/lib/api";
import { useI18n } from "@/lib/i18n";

const KINDS = ["", "db", "knowledge", "pdf", "graph"];
const STATUSES = ["", "queued", "running", "succeeded", "failed", "cancelled", "interrupted"];

function fmtMs(ms?: number | null): string {
  return ms == null ? "—" : `${(ms / 1000).toFixed(1)}s`;
}

function summaryText(summary: Record<string, unknown>): string {
  const parts = Object.entries(summary || {})
    .filter(([, v]) => v !== null && v !== undefined && v !== "")
    .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.length : String(v)}`);
  return parts.join(" · ") || "—";
}

function statusTone(s: string): string {
  if (s === "succeeded") return "text-ok";
  if (s === "failed") return "text-danger";
  if (s === "cancelled" || s === "interrupted") return "text-warn";
  return "text-accent";
}

export default function IngestAuditPage() {
  const { t } = useI18n();
  const [rows, setRows] = useState<IngestAuditRow[]>([]);
  const [kind, setKind] = useState("");
  const [status, setStatus] = useState("");
  const [operator, setOperator] = useState("");
  const [loading, setLoading] = useState(true);
  const [forbidden, setForbidden] = useState(false);
  const [error, setError] = useState("");

  const query = useCallback(
    () => ({ kind: kind || undefined, status: status || undefined,
              operator: operator || undefined, limit: 200 }),
    [kind, status, operator],
  );

  const load = useCallback(async () => {
    setLoading(true); setError("");
    try {
      const d = await getIngestAudit(query());
      setRows(d.rows);
    } catch (e) {
      if (e instanceof ApiError && e.status === 403) setForbidden(true);
      else setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [query]);

  useEffect(() => { void load(); }, [load]);

  const exportCsv = async () => {
    try {
      await downloadIngestAuditCsv(query());
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <main className="scroll-slim min-h-full flex-1 overflow-y-auto bg-canvas px-6 py-6 text-fg">
      <div className="mx-auto max-w-6xl">
        <PageHeader
          icon="console"
          title={t.ingestAuditTitle}
          subtitle={t.ingestAuditSub}
          backHref="/system/ingest"
          backLabel={t.ingestAuditBack}
          actions={
            !forbidden ? (
              <button
                onClick={() => void exportCsv()}
                className="flex items-center gap-1 rounded-xl border border-line px-3 py-1.5 text-xs font-medium text-dim transition hover:border-accent/40 hover:bg-accent-soft hover:text-accent"
              >
                <Icon name="download" size={13} /> {t.ingestAuditExport}
              </button>
            ) : undefined
          }
        />

        {forbidden && (
          <div className="flex items-center gap-2 rounded-xl border border-warn/30 bg-warn/10 px-3.5 py-3 text-sm text-warn">
            <Icon name="shield" size={16} /> {t.ingestForbidden}
          </div>
        )}

        {!forbidden && (
          <div className="space-y-4">
            <section className="flex flex-wrap items-end gap-3 rounded-2xl border border-line bg-panel p-4 shadow-card">
              <label className="flex flex-col gap-1 text-xs text-dim">
                {t.ingestAuditFilterKind}
                <select
                  value={kind}
                  onChange={(e) => setKind(e.target.value)}
                  className="rounded-lg border border-line bg-panel-2 px-2.5 py-1.5 text-xs text-fg"
                >
                  {KINDS.map((k) => (
                    <option key={k} value={k}>{k || t.ingestAuditAll}</option>
                  ))}
                </select>
              </label>
              <label className="flex flex-col gap-1 text-xs text-dim">
                {t.ingestAuditFilterStatus}
                <select
                  value={status}
                  onChange={(e) => setStatus(e.target.value)}
                  className="rounded-lg border border-line bg-panel-2 px-2.5 py-1.5 text-xs text-fg"
                >
                  {STATUSES.map((s) => (
                    <option key={s} value={s}>{s || t.ingestAuditAll}</option>
                  ))}
                </select>
              </label>
              <label className="flex flex-col gap-1 text-xs text-dim">
                {t.ingestAuditFilterOperator}
                <input
                  value={operator}
                  onChange={(e) => setOperator(e.target.value)}
                  className="rounded-lg border border-line bg-panel-2 px-2.5 py-1.5 text-xs text-fg outline-none focus:border-accent/50"
                />
              </label>
              <button
                onClick={() => void load()}
                className="brand-grad flex items-center gap-1.5 rounded-xl px-3.5 py-1.5 text-xs font-medium text-white shadow-card transition hover:brightness-110"
              >
                <Icon name="search" size={13} /> {t.ingestAuditQuery}
              </button>
              {error && <span className="text-[11px] text-danger">{error}</span>}
            </section>

            <section className="rounded-2xl border border-line bg-panel shadow-card">
              {loading && <p className="p-4 text-xs text-faint">…</p>}
              {!loading && !rows.length && (
                <p className="p-4 text-xs text-faint">{t.ingestAuditEmpty}</p>
              )}
              {!loading && !!rows.length && (
                <div className="overflow-x-auto">
                  <table className="w-full text-xs">
                    <thead>
                      <tr className="border-b border-line text-left text-faint">
                        <th className="px-3 py-2 font-medium">{t.ingestAuditTime}</th>
                        <th className="px-3 py-2 font-medium">{t.ingestAuditOperator}</th>
                        <th className="px-3 py-2 font-medium">{t.ingestAuditFilterKind}</th>
                        <th className="px-3 py-2 font-medium">{t.ingestAuditFile}</th>
                        <th className="px-3 py-2 font-medium">{t.ingestAuditFilterStatus}</th>
                        <th className="px-3 py-2 font-medium">{t.ingestAuditElapsed}</th>
                        <th className="px-3 py-2 font-medium">{t.ingestAuditSummary}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((r) => (
                        <tr key={r.id} className="border-b border-line/60 last:border-0">
                          <td className="whitespace-nowrap px-3 py-2 text-faint">
                            {(r.created_at || "").replace("T", " ").slice(0, 19)}
                          </td>
                          <td className="px-3 py-2 text-dim">{r.operator || "—"}</td>
                          <td className="px-3 py-2 text-dim">{r.kind}</td>
                          <td className="max-w-[220px] truncate px-3 py-2 text-dim">{r.filename}</td>
                          <td className={`whitespace-nowrap px-3 py-2 ${statusTone(r.status)}`}>
                            {r.status}{r.dry_run ? " · dry-run" : ""}
                          </td>
                          <td className="whitespace-nowrap px-3 py-2 text-dim">{fmtMs(r.elapsed_ms)}</td>
                          <td className="px-3 py-2 text-faint">{summaryText(r.summary)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </div>
        )}
      </div>
    </main>
  );
}
