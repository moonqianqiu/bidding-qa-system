"use client";

// A10 评估页（正式版）：两轨质量仪表盘。
//   · Agent 端到端：工具选择率 / hit_cap / p95 / 用例数
//   · 检索召回：recall@5 / nDCG@5 / MRR / 用例数
// 数据：GET /api/eval/runs?kind=&limit=（按轨取全历史，行内附轻量 summary）
//      + GET /api/eval/runs/{name}（点开某行时懒加载逐用例 cases）
//      + GET /api/system/metrics 的 online_eval 节（在线实时，管理员）。
// 失败用例标红；检索无分数概念，故两轨分开、不再用同一把“分数”尺子。

import { useEffect, useMemo, useState } from "react";
import {
  ApiError, getEvalRun, getEvalRuns, getMetrics,
  type EvalDetail, type EvalRun, type Metrics,
} from "@/lib/api";
import { useI18n, type Dict } from "@/lib/i18n";
import type { ChartSpec } from "@/lib/types";
import PageHeader from "@/components/PageHeader";
import ChartBlock from "@/components/ChartBlock";
import Icon from "@/components/Icon";
import InfoDot from "@/components/InfoDot";

type Tab = "agent" | "retrieval";

const LIMIT_PER_TRACK = 100; // 每轨最多取 100 条（远大于历史快照数，趋势够用）

const pct = (v: unknown): string =>
  v == null || Number.isNaN(Number(v)) ? "—" : `${Math.round(Number(v) * 100)}%`;
const numOr = (v: unknown): string => (v == null ? "—" : Number(v).toLocaleString());
const secs = (v: unknown): string =>
  v == null ? "—" : `${(Number(v) / 1000).toFixed(1)}s`;

function parseDate(name: string): string {
  const m = name.match(/(\d{8})/);
  if (!m) return "";
  const d = m[1];
  return `${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6, 8)}`;
}

// 检索快照名解析：`retrieval_<date>_<golden>_<collection|mode>_...`。
// 兼容两种历史命名（含 `bidqa_` 集合段 或 直接 `hybrid`/`bm25_` 模式段）。
function retrMeta(name: string): { golden: string; mode: string } | null {
  // 必须能识别出 rag_* 黄金集；无法归属的历史快照返回 null（不进趋势，避免噪声标签）
  const g = name.match(/^retrieval_\d{8}_(rag_[a-z0-9_]+?)_(?:bidqa_|hybrid|bm25_|[0-9a-f]{6,}_)/i)?.[1];
  if (!g) return null;
  const mode = /hybrid/i.test(name) ? "hybrid" : /bm25/i.test(name) ? "bm25" : "single";
  return { golden: g, mode };
}

function TrackCard({ title, run, kind }: { title: string; run?: EvalRun; kind: Tab }) {
  const { t } = useI18n();
  const s: any = run?.summary ?? {};
  const items = kind === "agent"
    ? [
        { label: "tool_selection", value: pct(s.tool_selection_accuracy), tip: t.tips.toolSelection },
        { label: t.colHitCap, value: pct(s.hit_cap_rate), tip: t.tips.hitCap },
        { label: "p95", value: secs(s.latency_p95_ms), tip: t.tips.p95 },
        { label: t.colCases, value: numOr(s.total ?? run?.total), tip: t.tips.cases },
      ]
    : [
        { label: "recall@5", value: pct(s.metrics_avg?.["recall@5"]), tip: t.tips.recall5 },
        { label: "nDCG@5", value: pct(s.metrics_avg?.["ndcg@5"]), tip: t.tips.ndcg5 },
        { label: "MRR", value: pct(s.metrics_avg?.["mrr"]), tip: t.tips.mrr },
        { label: t.colCases, value: numOr(s.total ?? run?.total), tip: t.tips.cases },
      ];
  return (
    <div className="rounded-2xl border border-line bg-panel p-4 shadow-card">
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-sm font-semibold text-fg">{title}</h2>
        {run && <span className="shrink-0 text-[10px] text-faint">{parseDate(run.name)}</span>}
      </div>
      {run ? (
        <>
          <p className="mt-1 truncate font-mono text-[10px] text-faint" title={run.name}>{run.name}</p>
          <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
            {items.map((it) => (
              <div key={it.label} className="rounded-lg bg-panel-2 px-2.5 py-2">
                <p className="flex items-center gap-1 text-[10px] text-faint">
                  <span className="truncate" title={it.label}>{it.label}</span>
                  <InfoDot text={it.tip} />
                </p>
                <p className="mt-0.5 text-base font-semibold tabular-nums text-fg">{it.value}</p>
              </div>
            ))}
          </div>
        </>
      ) : (
        <p className="mt-3 text-xs text-faint">{t.evalEmpty}</p>
      )}
    </div>
  );
}

function chip(k: string, v: string, tip?: string) {
  return (
    <span key={k} className="inline-flex items-center gap-1 rounded-lg bg-panel px-2 py-1 text-[10px] text-dim ring-1 ring-line">
      <span className="text-faint">{k}</span> <b className="font-semibold text-fg">{v}</b>
      {tip && <InfoDot text={tip} />}
    </span>
  );
}

function AgentDetail({ detail, loading, t }: { detail?: EvalDetail; loading: boolean; t: Dict }) {
  if (loading) return <p className="border-t border-line bg-panel-2/40 px-4 py-4 text-xs text-faint">…</p>;
  const s: any = detail?.summary ?? {};
  const cases = detail?.cases ?? [];
  const chips: [string, string, string?][] = [
    ["tool_selection_accuracy", pct(s.tool_selection_accuracy), t.tips.toolSelection],
    ["hit_cap_rate", pct(s.hit_cap_rate), t.tips.hitCap],
    ["clarify_trigger_rate", pct(s.clarify_trigger_rate), t.tips.clarifyRate],
    ["plan_rate", pct(s.plan_rate), t.tips.planRate],
    ["latency_p95_ms", secs(s.latency_p95_ms), t.tips.p95],
    ["reflected_count", numOr(s.reflected_count), t.tips.reflectedCount],
    ["total", numOr(s.total), t.tips.cases],
  ];
  return (
    <div className="border-t border-line bg-panel-2/40 px-4 py-3">
      <div className="flex flex-wrap gap-1.5">{chips.map(([k, v, tip]) => chip(k, v, tip))}</div>
      <div className="mt-3 overflow-x-auto rounded-lg border border-line bg-panel">
        <table className="w-full text-[11px]">
          <thead>
            <tr className="border-b border-line bg-panel-2 text-left text-faint">
              <th className="px-2.5 py-2 font-medium">id</th>
              <th className="px-2.5 py-2 font-medium">{t.colQuestion}</th>
              <th className="px-2.5 py-2 font-medium">{t.colExpected}</th>
              <th className="px-2.5 py-2 font-medium">{t.colUsed}</th>
              <th className="px-2.5 py-2 font-medium">{t.colHit}</th>
              <th className="px-2.5 py-2 font-medium">{t.colRounds}</th>
              <th className="px-2.5 py-2 font-medium">{t.colHitCap}</th>
              <th className="px-2.5 py-2 font-medium">{t.colElapsed}</th>
              <th className="px-2.5 py-2 font-medium">{t.colPass}</th>
            </tr>
          </thead>
          <tbody>
            {cases.map((c: any, i: number) => (
              <tr
                key={c.id ?? i}
                className={`border-b border-line/50 last:border-0 ${c.pass === false ? "bg-danger/5" : ""}`}
              >
                <td className="whitespace-nowrap px-2.5 py-1.5 font-mono text-dim">{c.id}</td>
                <td className="max-w-[260px] truncate px-2.5 py-1.5 text-fg" title={c.question}>{c.question}</td>
                <td className="whitespace-nowrap px-2.5 py-1.5 font-mono text-dim">{(c.expected_tools ?? []).join(", ") || "—"}</td>
                <td className="whitespace-nowrap px-2.5 py-1.5 font-mono text-dim">{(c.used_tools ?? []).join(", ") || "—"}</td>
                <td className="px-2.5 py-1.5">{c.tool_hit ? <span className="text-ok">✓</span> : <span className="text-danger">✗</span>}</td>
                <td className="px-2.5 py-1.5 tabular-nums text-dim">{c.rounds ?? "—"}</td>
                <td className="px-2.5 py-1.5">{c.hit_cap ? <span className="text-warn">⚠</span> : <span className="text-faint">—</span>}</td>
                <td className="whitespace-nowrap px-2.5 py-1.5 tabular-nums text-dim">{secs(c.elapsed_ms)}</td>
                <td className="px-2.5 py-1.5">{c.pass ? <span className="text-ok">✓</span> : <span className="text-danger">✗</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function RetrievalDetail({ detail, loading, t }: { detail?: EvalDetail; loading: boolean; t: Dict }) {
  if (loading) return <p className="border-t border-line bg-panel-2/40 px-4 py-4 text-xs text-faint">…</p>;
  const s: any = detail?.summary ?? {};
  const m: any = s.metrics_avg ?? {};
  const cases = detail?.cases ?? [];
  const chips: [string, string, string?][] = [
    ["measured", numOr(s.measured)],
    ["not_measured", numOr(s.not_measured)],
    ["empty_ranked", numOr(s.empty_ranked)],
    ["recall@5", pct(m["recall@5"]), t.tips.recall5],
    ["recall@10", pct(m["recall@10"]), t.tips.recall5],
    ["ndcg@5", pct(m["ndcg@5"]), t.tips.ndcg5],
    ["ndcg@10", pct(m["ndcg@10"]), t.tips.ndcg5],
    ["mrr", pct(m.mrr), t.tips.mrr],
  ];
  return (
    <div className="border-t border-line bg-panel-2/40 px-4 py-3">
      <div className="flex flex-wrap gap-1.5">{chips.map(([k, v, tip]) => chip(k, v, tip))}</div>
      <div className="mt-3 overflow-x-auto rounded-lg border border-line bg-panel">
        <table className="w-full text-[11px]">
          <thead>
            <tr className="border-b border-line bg-panel-2 text-left text-faint">
              <th className="px-2.5 py-2 font-medium">id</th>
              <th className="px-2.5 py-2 font-medium">{t.colQuestion}</th>
              <th className="px-2.5 py-2 font-medium">{t.colMode}</th>
              <th className="px-2.5 py-2 font-medium">{t.colHits}</th>
              <th className="px-2.5 py-2 font-medium">recall@5</th>
              <th className="px-2.5 py-2 font-medium">nDCG@5</th>
              <th className="px-2.5 py-2 font-medium">MRR</th>
            </tr>
          </thead>
          <tbody>
            {cases.map((c: any, i: number) => {
              const cm: any = c.metrics ?? {};
              return (
                <tr key={c.id ?? i} className="border-b border-line/50 last:border-0">
                  <td className="whitespace-nowrap px-2.5 py-1.5 font-mono text-dim">{c.id}</td>
                  <td className="max-w-[300px] truncate px-2.5 py-1.5 text-fg" title={c.question}>{c.question}</td>
                  <td className="whitespace-nowrap px-2.5 py-1.5 text-dim">{c.mode ?? "—"}</td>
                  <td className="px-2.5 py-1.5 tabular-nums text-dim">{c.hits ?? "—"}</td>
                  <td className="px-2.5 py-1.5 tabular-nums text-fg">{pct(cm["recall@5"])}</td>
                  <td className="px-2.5 py-1.5 tabular-nums text-fg">{pct(cm["ndcg@5"])}</td>
                  <td className="px-2.5 py-1.5 tabular-nums text-fg">{pct(cm.mrr)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function RunRow({
  run, detail, loading, open, onToggle,
}: { run: EvalRun; detail?: EvalDetail; loading: boolean; open: boolean; onToggle: () => void }) {
  const { t } = useI18n();
  const s: any = run.summary ?? {};
  const isAgent = run.kind === "agent";
  const chips: [string, string][] = isAgent
    ? [
        ["tool_sel", pct(s.tool_selection_accuracy)],
        ["hit_cap", pct(s.hit_cap_rate)],
        ["p95", secs(s.latency_p95_ms)],
      ]
    : [
        ["recall@5", pct(s.metrics_avg?.["recall@5"])],
        ["nDCG@5", pct(s.metrics_avg?.["ndcg@5"])],
        ["MRR", pct(s.metrics_avg?.["mrr"])],
      ];
  return (
    <div className="border-b border-line/60 last:border-0">
      <button
        onClick={onToggle}
        aria-expanded={open}
        className="flex w-full items-center gap-2.5 px-4 py-2.5 text-left transition hover:bg-panel-2/60"
      >
        <Icon name="chevron-right" size={13} className={`shrink-0 text-faint transition-transform ${open ? "rotate-90" : ""}`} />
        <span className="min-w-0 flex-1 truncate font-mono text-[11px] text-dim" title={run.name}>{run.name}</span>
        <span className="hidden shrink-0 text-[10px] text-faint sm:block">{parseDate(run.name)}</span>
        <span className="hidden shrink-0 rounded-md bg-panel-2 px-1.5 py-0.5 text-[10px] text-dim ring-1 ring-line md:inline">
          {numOr(run.total)} {t.colCases}
        </span>
        <span className="flex shrink-0 gap-1.5">
          {chips.map(([k, v]) => (
            <span key={k} className="hidden rounded-md bg-panel-2 px-1.5 py-0.5 text-[10px] text-dim ring-1 ring-line lg:inline">
              <span className="text-faint">{k}</span> <b className="font-semibold text-fg">{v}</b>
            </span>
          ))}
        </span>
      </button>
      {open && (isAgent
        ? <AgentDetail detail={detail} loading={loading} t={t} />
        : <RetrievalDetail detail={detail} loading={loading} t={t} />)}
    </div>
  );
}

function OnlineSection({ metrics, err }: { metrics: Metrics | null; err: string }) {
  const { t } = useI18n();
  const oe: any = (metrics as any)?.online_eval ?? {};
  const rows: [string, string][] = [
    ["behavior", numOr(oe.behavior)],
    ["sampled", numOr(oe.sampled)],
    ["judged", numOr(oe.judged)],
    ["judge_fail", numOr(oe.judge_fail)],
    ["down_feedback", numOr(oe.down_feedback)],
    ["dedup_skipped", numOr(oe.dedup_skipped)],
    ["queued", numOr(oe.queued)],
    ["dropped", numOr(oe.dropped)],
  ];
  const tipMap: Record<string, string> = {
    behavior: t.tips.behavior,
    sampled: t.tips.sampled,
    judged: t.tips.judged,
    judge_fail: t.tips.judgeFail,
    down_feedback: t.tips.downFeedback,
    dedup_skipped: t.tips.dedup,
    queued: t.tips.queued,
    dropped: t.tips.dropped,
  };
  return (
    <div className="mt-4 rounded-2xl border border-line bg-panel p-4 shadow-card">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="flex items-center gap-1.5 text-sm font-semibold text-fg">
          <Icon name="clock" size={15} className="text-accent" />
          {t.evalOnline}
        </h2>
        {metrics && (
          <>
            <span
              className={`rounded-md px-1.5 py-0.5 text-[10px] font-medium ${
                oe.enabled ? "bg-ok/10 text-ok" : "bg-panel-2 text-faint ring-1 ring-line"
              }`}
            >
              {oe.enabled ? t.evalOn : t.evalOff}
            </span>
            <span className="inline-flex items-center gap-1 text-[10px] text-faint">
              {t.evalSampleRate} {oe.sample_rate != null ? oe.sample_rate : "—"}
              <InfoDot text={t.tips.sampleRate} />
            </span>
          </>
        )}
        <span className="ml-auto text-[10px] text-faint">{t.evalOnlineHint}</span>
      </div>
      {err ? (
        <p className="mt-2 text-xs text-faint">{err === "admin" ? t.evalOnlineAdminOnly : err}</p>
      ) : !metrics ? (
        <p className="mt-2 text-xs text-faint">…</p>
      ) : (
        <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-8">
          {rows.map(([k, v]) => (
            <div key={k} className="rounded-lg bg-panel-2 px-2.5 py-2">
              <p className="flex items-center gap-1 text-[10px] text-faint">
                <span className="truncate" title={k}>{k}</span>
                {tipMap[k] && <InfoDot text={tipMap[k]} />}
              </p>
              <p className="mt-0.5 text-base font-semibold tabular-nums text-fg">{v}</p>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export default function EvalPage() {
  const { t } = useI18n();
  const [runs, setRuns] = useState<EvalRun[] | null>(null);
  const [details, setDetails] = useState<Record<string, EvalDetail>>({});
  const [loadingDetail, setLoadingDetail] = useState<string | null>(null);
  const [closed, setClosed] = useState(false);
  const [error, setError] = useState("");
  const [tab, setTab] = useState<Tab>("agent");
  const [openName, setOpenName] = useState<string | null>(null);
  const [metrics, setMetrics] = useState<Metrics | null>(null);
  const [metricsErr, setMetricsErr] = useState("");

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        // 两轨分别取全历史（默认 20 条会被检索快照挤占，agent 历史看不到）
        const [a, r] = await Promise.all([
          getEvalRuns({ kind: "agent", limit: LIMIT_PER_TRACK }),
          getEvalRuns({ kind: "retrieval", limit: LIMIT_PER_TRACK }),
        ]);
        if (!alive) return;
        setRuns([...a.runs, ...r.runs]);
      } catch (err) {
        if (!alive) return;
        if (err instanceof ApiError && err.status === 404) setClosed(true);
        else setError(err instanceof Error ? err.message : String(err));
      }
    })();
    getMetrics()
      .then((m) => { if (alive) setMetrics(m); })
      .catch((e) => {
        if (!alive) return;
        setMetricsErr(e instanceof ApiError && e.status === 403 ? "admin" : (e instanceof Error ? e.message : String(e)));
      });
    return () => { alive = false; };
  }, []);

  const toggleRow = async (name: string) => {
    if (openName === name) {
      setOpenName(null);
      return;
    }
    setOpenName(name);
    if (!details[name]) {
      setLoadingDetail(name);
      try {
        const d = await getEvalRun(name);
        setDetails((m) => ({ ...m, [name]: d }));
      } catch {
        setDetails((m) => ({ ...m, [name]: {} }));
      } finally {
        setLoadingDetail((cur) => (cur === name ? null : cur));
      }
    }
  };

  const latestAgent = runs?.find((r) => r.kind === "agent");
  const latestRetrieval = runs?.find((r) => r.kind === "retrieval");

  // 趋势：Agent 全历史工具选择率；检索取各黄金集最新一次 recall@5
  const agentTrend = useMemo<ChartSpec | null>(() => {
    if (!runs) return null;
    const items = runs
      .filter((r) => r.kind === "agent")
      .map((r) => ({ date: parseDate(r.name), value: Number(r.summary?.tool_selection_accuracy) }))
      .filter((x) => !Number.isNaN(x.value))
      .sort((a, b) => a.date.localeCompare(b.date))
      .map((x) => ({ label: x.date.slice(5), value: x.value }));
    return items.length ? { id: "eval:agent", kind: "bar", title: t.evalTrendAgent, format: "ratio", max: 1, items } : null;
  }, [runs, t]);

  const retrievalTrend = useMemo<ChartSpec | null>(() => {
    if (!runs) return null;
    // 按「黄金集·模式」取各自最新一次 recall@5（hybrid 与 bm25 灾备分开看，不混淆）
    const latest = new Map<string, { date: string; value: number; label: string }>();
    for (const r of runs) {
      if (r.kind !== "retrieval") continue;
      const v = r.summary?.metrics_avg?.["recall@5"];
      if (v == null) continue;
      const meta = retrMeta(r.name);
      if (!meta) continue;
      const { golden, mode } = meta;
      const key = `${golden}|${mode}`;
      const date = parseDate(r.name);
      const cur = latest.get(key);
      if (!cur || date >= cur.date) {
        latest.set(key, { date, value: Number(v), label: `${golden.replace(/^rag_/, "")}·${mode}` });
      }
    }
    const items = [...latest.values()].map((o) => ({ label: o.label, value: o.value }));
    return items.length ? { id: "eval:retr", kind: "bar", title: t.evalTrendRetrieval, format: "ratio", max: 1, items } : null;
  }, [runs, t]);

  const tabRuns = useMemo(() => {
    if (!runs) return [];
    return runs.filter((r) => r.kind === tab);
  }, [runs, tab]);

  const counts = useMemo(() => {
    const a = runs?.filter((r) => r.kind === "agent").length ?? 0;
    const r = runs?.filter((r) => r.kind === "retrieval").length ?? 0;
    return { agent: a, retrieval: r };
  }, [runs]);

  return (
    <main className="scroll-slim mx-auto min-h-full max-w-6xl overflow-y-auto bg-canvas px-6 py-6 text-fg">
      <PageHeader icon="flask" title={t.evalTitle} subtitle={t.evalSub} backLabel={t.dashBack} />

      {closed && (
        <p className="mt-2 flex items-start gap-2 rounded-2xl border border-warn/30 bg-warn/10 p-4 text-sm text-warn">
          <Icon name="alert" size={16} className="mt-0.5 shrink-0" />
          <span>
            {t.evalClosedHead}
            <code className="mx-1 rounded-md bg-panel-2 px-1.5 py-0.5 font-mono text-xs text-accent">
              uv run bidqa eval --golden eval/golden/agent_v0.jsonl --mode agent
            </code>
            {t.evalClosedTail}
          </span>
        </p>
      )}
      {error && (
        <p className="mt-3 flex items-center gap-1.5 text-xs text-danger"><Icon name="alert" size={13} /> {error}</p>
      )}

      {runs && (
        <>
          {/* 两轨最新成绩 */}
          <div className="grid gap-3 lg:grid-cols-2">
            <TrackCard title={t.evalTrackAgent} run={latestAgent} kind="agent" />
            <TrackCard title={t.evalTrackRetrieval} run={latestRetrieval} kind="retrieval" />
          </div>

          {/* 指标趋势 */}
          {(agentTrend || retrievalTrend) && (
            <div className="mt-4 grid gap-3 lg:grid-cols-2">
              {agentTrend && <ChartBlock chart={agentTrend} titleTip={t.tips.trendAgent} />}
              {retrievalTrend && <ChartBlock chart={retrievalTrend} titleTip={t.tips.trendRetrieval} />}
            </div>
          )}

          {/* 在线实时（管理员） */}
          <OnlineSection metrics={metrics} err={metricsErr} />

          {/* 快照列表 + 懒加载明细下钻 */}
          <section className="mt-4 overflow-hidden rounded-2xl border border-line bg-panel shadow-card">
            <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-3">
              <h2 className="text-sm font-semibold text-fg">{t.evalSnapshots}</h2>
              <div className="ml-auto flex items-center gap-1.5">
                {(["agent", "retrieval"] as const).map((k) => (
                  <button
                    key={k}
                    onClick={() => { setTab(k); setOpenName(null); }}
                    className={`rounded-full px-3 py-1 text-[11px] font-medium transition ${
                      tab === k
                        ? "brand-grad text-white shadow-sm"
                        : "border border-line text-dim hover:border-accent/40 hover:text-accent"
                    }`}
                  >
                    {k === "agent" ? t.evalTrackAgent : t.evalTrackRetrieval} · {counts[k]}
                  </button>
                ))}
              </div>
            </div>
            {tabRuns.length === 0 ? (
              <p className="py-10 text-center text-xs text-faint">{t.evalEmpty}</p>
            ) : (
              tabRuns.map((r) => (
                <RunRow
                  key={r.name}
                  run={r}
                  detail={details[r.name]}
                  loading={loadingDetail === r.name}
                  open={openName === r.name}
                  onToggle={() => void toggleRow(r.name)}
                />
              ))
            )}
          </section>
        </>
      )}
    </main>
  );
}
