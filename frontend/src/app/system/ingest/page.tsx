"use client";

// 数据入库（admin-only，P1：db / knowledge）。
// 上传走 base64 JSON（沿用 /api/vision 风格，无 multipart 依赖）；任务化 + 轮询进度。
// 安全：仅管理员（/api/system/ingest 前缀门禁）；默认 dry-run 不写库。

import { useCallback, useEffect, useState } from "react";
import PageHeader from "@/components/PageHeader";
import Icon from "@/components/Icon";
import {
  ApiError, cancelIngestJob, createIngestJob, downloadIngestArtifact,
  getIngestJob, getIngestJobs, type IngestJob, type IngestKind,
} from "@/lib/api";
import { useI18n, type Dict } from "@/lib/i18n";

const TERMINAL = new Set(["succeeded", "failed", "cancelled", "interrupted"]);

function readBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => {
      const s = String(r.result || "");
      resolve(s.includes(",") ? s.slice(s.indexOf(",") + 1) : s);
    };
    r.onerror = () => reject(r.error);
    r.readAsDataURL(file);
  });
}

function statusText(s: string, t: Dict): string {
  switch (s) {
    case "queued": return t.ingestStatusQueued;
    case "running": return t.ingestStatusRunning;
    case "succeeded": return t.ingestStatusSucceeded;
    case "failed": return t.ingestStatusFailed;
    case "cancelled": return t.ingestStatusCancelled;
    case "interrupted": return t.ingestStatusInterrupted;
    default: return s;
  }
}

function phaseText(p: string, t: Dict): string {
  switch (p) {
    case "start": return t.ingestPhaseStart;
    case "parse": return t.ingestPhaseParse;
    case "write": return t.ingestPhaseWrite;
    case "embed": return t.ingestPhaseEmbed;
    case "done": return t.ingestPhaseDone;
    default: return p;
  }
}

function statusTone(s: string): string {
  if (s === "succeeded") return "text-ok";
  if (s === "failed") return "text-danger";
  if (s === "cancelled" || s === "interrupted") return "text-warn";
  return "text-accent";
}

function JobSummary({ job, t }: { job: IngestJob; t: Dict }) {
  const r = (job.result || {}) as Record<string, unknown>;
  const chips: string[] = [];
  if (typeof r.rows === "number") chips.push(`${t.ingestRows}: ${r.rows}`);
  if (typeof r.chunks === "number") chips.push(`${t.ingestChunks}: ${r.chunks}`);
  if (typeof r.written === "number") chips.push(`${t.ingestWritten}: ${r.written}`);
  if (typeof r.upserted === "number") chips.push(`${t.ingestUpserted}: ${r.upserted}`);
  if (Array.isArray(r.rejected) && r.rejected.length) chips.push(`${t.ingestRejected}: ${r.rejected.length}`);
  if (Array.isArray(r.warnings) && r.warnings.length) chips.push(`⚠ ${r.warnings.length}`);
  const pct = job.progress.total > 0
    ? Math.min(100, Math.round((job.progress.done / job.progress.total) * 100))
    : null;
  return (
    <div className="rounded-2xl border border-line bg-panel p-4 shadow-card">
      <div className="mb-2 flex flex-wrap items-center gap-2 text-sm">
        <Icon name="database" size={15} className="text-accent" />
        <span className="font-medium text-fg">{job.filename}</span>
        <span className="rounded-md border border-line px-1.5 py-0.5 text-[11px] text-dim">{job.kind}</span>
        <span className={`text-[11px] font-medium ${statusTone(job.status)}`}>
          {statusText(job.status, t)}{job.dry_run ? " · dry-run" : ""}
        </span>
        {(job.status === "queued" || job.status === "running") && (
          <button
            onClick={() => void cancelIngestJob(job.id)}
            className="ml-auto rounded-lg border border-danger/30 px-2 py-1 text-[11px] text-danger transition hover:bg-danger/10"
          >
            {t.ingestCancel}
          </button>
        )}
      </div>

      {job.status === "running" && (
        <div className="mb-2">
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-panel-2">
            <div
              className={`h-full rounded-full bg-accent transition-all ${pct === null ? "w-1/3 animate-pulse" : ""}`}
              style={pct === null ? undefined : { width: `${pct}%` }}
            />
          </div>
          <div className="mt-1 flex justify-between text-[11px] text-faint">
            <span>{t.ingestPhase}: {phaseText(job.progress.phase, t)}</span>
            <span>{job.progress.total > 0 ? `${job.progress.done}/${job.progress.total}` : "…"}</span>
          </div>
        </div>
      )}

      {job.error && <p className="mb-2 text-[11px] text-danger">{job.error}</p>}

      {!!chips.length && (
        <div className="flex flex-wrap gap-1.5 text-[11px]">
          {chips.map((c, i) => (
            <span key={i} className="rounded-md border border-line bg-panel-2 px-2 py-0.5 text-dim">{c}</span>
          ))}
        </div>
      )}

      {!!job.artifacts?.length && (
        <div className="mt-2 flex flex-wrap gap-2 text-[11px]">
          {job.artifacts.map((name) => (
            <button
              key={name}
              onClick={() => void downloadIngestArtifact(job.id, name)}
              className="flex items-center gap-1 rounded-lg border border-line px-2 py-1 text-dim transition hover:border-accent/40 hover:text-accent"
            >
              <Icon name="download" size={12} /> {name}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

export default function IngestPage() {
  const { t } = useI18n();
  const [kind, setKind] = useState<IngestKind>("db");
  const [file, setFile] = useState<File | null>(null);
  const [sheet, setSheet] = useState("");
  const [batchId, setBatchId] = useState("");
  const [dryRun, setDryRun] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [forbidden, setForbidden] = useState(false);
  const [job, setJob] = useState<IngestJob | null>(null);
  const [jobs, setJobs] = useState<IngestJob[]>([]);

  const loadJobs = useCallback(async () => {
    try {
      const d = await getIngestJobs(50);
      setJobs(d.jobs);
    } catch (e) {
      if (e instanceof ApiError && e.status === 403) setForbidden(true);
    }
  }, []);

  useEffect(() => { void loadJobs(); }, [loadJobs]);

  // 轮询当前活动任务
  useEffect(() => {
    if (!job || TERMINAL.has(job.status)) return;
    const id = window.setInterval(async () => {
      try {
        const j = await getIngestJob(job.id);
        setJob(j);
        if (TERMINAL.has(j.status)) {
          window.clearInterval(id);
          void loadJobs();
        }
      } catch { /* 瞬时错误忽略，下轮再试 */ }
    }, 1500);
    return () => window.clearInterval(id);
  }, [job, loadJobs]);

  const start = async () => {
    if (!file || busy) return;
    setBusy(true); setError("");
    try {
      const content_base64 = await readBase64(file);
      const res = await createIngestJob({
        kind, filename: file.name, content_base64, dry_run: dryRun,
        sheet: sheet.trim() || undefined, batch_id: batchId.trim() || undefined,
      });
      setJob(await getIngestJob(res.id));
      void loadJobs();
    } catch (e) {
      if (e instanceof ApiError && e.status === 403) setForbidden(true);
      else setError(`${t.ingestLoadFail}: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="scroll-slim min-h-full flex-1 overflow-y-auto bg-base px-6 py-6 text-fg">
      <div className="mx-auto max-w-5xl">
        <PageHeader icon="database" title={t.ingestTitle} subtitle={t.ingestSub} backLabel={t.consoleBack} />

        {forbidden && (
          <div className="flex items-center gap-2 rounded-xl border border-warn/30 bg-warn/10 px-3.5 py-3 text-sm text-warn">
            <Icon name="shield" size={16} /> {t.ingestForbidden}
          </div>
        )}

        {!forbidden && (
          <div className="space-y-4">
            {/* 上传表单 */}
            <section className="rounded-2xl border border-line bg-panel p-4 shadow-card">
              <div className="grid gap-3 sm:grid-cols-2">
                <label className="flex flex-col gap-1 text-xs text-dim">
                  {t.ingestKind}
                  <select
                    value={kind}
                    onChange={(e) => setKind(e.target.value as IngestKind)}
                    className="rounded-lg border border-line bg-panel-2 px-2.5 py-1.5 text-xs text-fg outline-none focus:border-accent/50"
                  >
                    <option value="db">{t.ingestDb}</option>
                    <option value="knowledge">{t.ingestKnowledge}</option>
                  </select>
                </label>
                <label className="flex flex-col gap-1 text-xs text-dim">
                  {t.ingestFile}
                  <input
                    type="file"
                    accept=".xlsx,.xls"
                    onChange={(e) => setFile(e.target.files?.[0] ?? null)}
                    className="rounded-lg border border-line bg-panel-2 px-2.5 py-1.5 text-xs text-fg file:mr-2 file:rounded-md file:border-0 file:bg-accent-soft file:px-2 file:py-1 file:text-accent"
                  />
                </label>
                {kind === "db" && (
                  <label className="flex flex-col gap-1 text-xs text-dim">
                    {t.ingestSheet}
                    <input
                      value={sheet}
                      onChange={(e) => setSheet(e.target.value)}
                      placeholder="Sheet1"
                      className="rounded-lg border border-line bg-panel-2 px-2.5 py-1.5 text-xs text-fg outline-none focus:border-accent/50"
                    />
                  </label>
                )}
                <label className="flex flex-col gap-1 text-xs text-dim">
                  {t.ingestBatchId}
                  <input
                    value={batchId}
                    onChange={(e) => setBatchId(e.target.value)}
                    placeholder="web-20261130"
                    className="rounded-lg border border-line bg-panel-2 px-2.5 py-1.5 text-xs text-fg outline-none focus:border-accent/50"
                  />
                </label>
              </div>

              <div className="mt-3 flex flex-wrap items-center gap-3">
                <label className="flex items-center gap-1.5 text-xs text-dim">
                  <input type="checkbox" checked={dryRun} onChange={(e) => setDryRun(e.target.checked)} />
                  {t.ingestDryRun}
                </label>
                <button
                  onClick={() => void start()}
                  disabled={!file || busy}
                  className="brand-grad flex items-center gap-1.5 rounded-xl px-3.5 py-1.5 text-xs font-medium text-white shadow-card transition hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  <Icon name="database" size={13} />
                  {busy ? t.ingestStarting : t.ingestStart}
                </button>
              </div>
              {error && <p className="mt-2 text-[11px] text-danger">{error}</p>}
            </section>

            {/* 当前任务 */}
            {job && <JobSummary job={job} t={t} />}

            {/* 历史 */}
            <section className="rounded-2xl border border-line bg-panel p-4 shadow-card">
              <div className="mb-2 flex items-center gap-2">
                <h2 className="text-sm font-semibold text-fg">{t.ingestHistory}</h2>
                <button
                  onClick={() => void loadJobs()}
                  className="ml-auto flex items-center gap-1 rounded-lg border border-line px-2 py-1 text-[11px] text-dim transition hover:border-accent/40 hover:text-accent"
                >
                  <Icon name="refresh" size={12} /> {t.ingestRefresh}
                </button>
              </div>
              {!jobs.length && <p className="text-xs text-faint">{t.ingestNoJobs}</p>}
              <ul className="divide-y divide-line/60">
                {jobs.map((j) => (
                  <li key={j.id}>
                    <button
                      onClick={() => setJob(j)}
                      className="flex w-full flex-wrap items-center gap-2 px-1 py-2 text-left text-xs transition hover:bg-panel-2"
                    >
                      <span className="font-mono text-[11px] text-faint">{j.id}</span>
                      <span className="rounded border border-line px-1 text-[10px] text-dim">{j.kind}</span>
                      <span className="min-w-0 flex-1 truncate text-dim">{j.filename}</span>
                      <span className={`text-[11px] ${statusTone(j.status)}`}>
                        {statusText(j.status, t)}{j.dry_run ? " · dry-run" : ""}
                      </span>
                      <span className="text-[10px] text-faint">{(j.created_at || "").replace("T", " ").slice(0, 19)}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          </div>
        )}
      </div>
    </main>
  );
}
