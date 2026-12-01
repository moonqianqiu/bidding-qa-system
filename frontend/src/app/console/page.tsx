"use client";

// A15 控制台（KPI 仪表盘布局，docs/02）——布局组装（C7 拆分后）：
// 数据轮询 useConsoleData（features/console）、「不可用」剥离与格式化 format.ts、
// 管理员动作区组件 features/console/{UserAdmin,GuestToggle,ConversationAdmin}。
// 30s 自动刷新 + 手动 ↻；403（非 admin）→ 页内提示态。
// 全语义 token（bg-canvas/bg-panel/border-line/text-fg…）——不硬编码 zinc（eval 页反例）。

import { useI18n } from "@/lib/i18n";
import { useConsoleData } from "@/features/console/useConsoleData";
import {
  availNeo, availPg, availQd, fmtUptime, num,
} from "@/features/console/format";
import ConversationAdmin from "@/features/console/ConversationAdmin";
import GuestToggle from "@/features/console/GuestToggle";
import UserAdmin from "@/features/console/UserAdmin";
import PageHeader from "@/components/PageHeader";
import Icon from "@/components/Icon";

export default function ConsolePage() {
  const { t } = useI18n();
  const d = useConsoleData();
  const { stats, health, metrics, logs, buffered, guestOn, forbidden, error, loaded } = d;

  const requests = Object.values(metrics?.requests ?? {}).reduce(
    (acc, r) => ({ count: acc.count + r.count, errors: acc.errors + r.errors }),
    { count: 0, errors: 0 },
  );

  const pg = availPg(stats?.pg);
  const qd = availQd(stats?.qdrant);
  const neo = availNeo(stats?.neo4j);
  const svcOk = health?.status === "ok";

  // 边计数明细挂卡片 title（5 类，缺失时回退到值本身——旧后端无该字段不冒错）
  const neoRelDetail = neo?.relationships
    ? Object.entries(neo.relationships)
        .map(([k, v]) => `${k} ${num(v)}`)
        .join(" · ")
    : undefined;

  const kpi: { label: string; value: string; tone?: "ok" | "warn"; title?: string }[] = [
    {
      label: t.kpiStatus,
      value: health ? (svcOk ? t.healthOk.replace("● ", "") : "degraded") : t.na,
      tone: health ? (svcOk ? "ok" : "warn") : undefined,
    },
    { label: t.kpiUptime, value: metrics ? fmtUptime(metrics.uptime_s) : t.na },
    { label: t.kpiRequests, value: metrics ? num(requests.count) : t.na },
    {
      label: t.kpiErrors,
      value: metrics ? num(requests.errors) : t.na,
      tone: requests.errors > 0 ? "warn" : undefined,
    },
    { label: t.kpiPgRows, value: stats ? (pg ? num(pg.bidding_procurement) : t.na) : "…" },
    { label: t.kpiVectors, value: stats ? (qd ? num(qd.vectors) : t.na) : "…" },
    { label: t.kpiGraphNodes, value: stats ? (neo ? num(neo.total) : t.na) : "…" },
    // 图谱关系：relationship_total 缺失/不可用 → t.na，绝不显示 0（硬约束 1）
    {
      label: t.kpiGraphRels,
      value:
        stats && neo?.relationship_total != null
          ? num(neo.relationship_total)
          : t.na,
      title: neoRelDetail,
    },
  ];

  const cardHead = "flex items-center gap-1.5 text-sm font-semibold text-fg";
  const card = "rounded-2xl border border-line bg-panel p-4 shadow-card";
  const refresh = () => {
    d.refreshCore();
    d.refreshLogs();
  };

  if (forbidden) {
    return (
      <main className="flex min-h-screen items-center justify-center px-4">
        <div className="max-w-sm rounded-2xl border border-line bg-panel p-6 text-center shadow-card">
          <p className="flex items-center justify-center gap-1.5 text-sm text-fg"><Icon name="shield" size={16} /> {t.consoleForbidden}</p>
          <a href="/" className="mt-4 inline-block text-xs text-dim hover:text-fg">
            {t.consoleBack}
          </a>
        </div>
      </main>
    );
  }

  return (
    <main className="scroll-slim mx-auto min-h-screen max-w-6xl overflow-y-auto px-4 py-6">
      <PageHeader
        icon="console"
        title={t.consoleTitle}
        backLabel={t.consoleBack.replace(/^←\s*/, "")}
        actions={
          <>
            <a
              href="/eval"
              className="flex items-center gap-1 rounded-xl border border-line px-3 py-1.5 text-xs font-medium text-dim transition hover:border-accent/40 hover:bg-accent-soft hover:text-accent"
            >
              <Icon name="flask" size={13} />
              {t.consoleEvalLink}
            </a>
            <button
              onClick={refresh}
              className="flex items-center gap-1 rounded-xl border border-line px-3 py-1.5 text-xs font-medium text-dim transition hover:border-accent/40 hover:bg-accent-soft hover:text-accent"
              title={t.consoleRefresh}
            >
              <Icon name="refresh" size={13} />
              {t.consoleRefresh}
            </button>
          </>
        }
      />
      {error && (
        <p className="mb-2 flex items-center gap-1.5 text-xs text-danger"><Icon name="alert" size={13} /> {error}</p>
      )}

      {/* KPI 行（8 卡 → 4×2 两行，减密；字号对齐看板） */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {kpi.map((c) => (
          <div key={c.label} className="rounded-xl border border-line bg-panel px-4 py-3.5 shadow-card">
            <p className="text-[11px] text-faint">{c.label}</p>
            <p
              className={`mt-1 truncate text-xl font-semibold tabular-nums ${
                c.tone === "ok" ? "text-ok" : c.tone === "warn" ? "text-warn" : "text-fg"
              }`}
              title={c.title ?? c.value}
            >
              {c.value}
            </p>
          </div>
        ))}
      </div>

      {/* 双栏 ①服务健康｜②运行时 */}
      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <section className={card}>
          <h3 className={cardHead}><Icon name="shield" size={15} className="text-accent" />{t.secHealth}</h3>
          <ul className="mt-2.5 space-y-1.5 text-xs">
            {Object.entries(health?.components ?? {}).map(([name, comp]) => (
              <li key={name} className="flex items-center justify-between">
                <span className="text-dim">{name}</span>
                <span className={comp.status === "ok" ? "text-ok" : "text-warn"}>
                  {comp.status === "ok" ? `● ${comp.latency_ms}ms` : `⚠ ${comp.status}`}
                </span>
              </li>
            ))}
            {health === null && <li className="text-faint">…</li>}
          </ul>
        </section>
        <section className={card}>
          <h3 className={cardHead}><Icon name="clock" size={15} className="text-accent" />{t.secRuntime}</h3>
          <ul className="mt-2.5 space-y-1.5 text-xs">
            {Object.entries(metrics?.resources ?? {}).map(([k, v]) => (
              <li key={k} className="flex items-center justify-between">
                <span className="text-dim">{k}</span>
                <span className="text-fg">{String(v)}</span>
              </li>
            ))}
            {metrics?.online_eval && (
              <li className="flex items-center justify-between">
                <span className="text-dim">online_eval</span>
                <span className="text-fg">
                  {metrics.online_eval.enabled ? `on @${metrics.online_eval.sample_rate}` : "off"}
                </span>
              </li>
            )}
            {metrics?.log_buffer_size !== undefined && (
              <li className="flex items-center justify-between">
                <span className="text-dim">log_buffer</span>
                <span className="text-fg">{t.logBuffered(metrics.log_buffer_size)}</span>
              </li>
            )}
            {metrics === null && <li className="text-faint">…</li>}
          </ul>
        </section>
      </div>

      {/* 双栏 ③数据规模｜④日志 */}
      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <section className={card}>
          <h3 className={cardHead}><Icon name="database" size={15} className="text-accent" />{t.secData}</h3>
          {!stats && <p className="mt-2 text-xs text-faint">…</p>}
          {stats?.pg && (
            <div className="mt-2 text-xs">
              <p className="text-faint">postgres</p>
              <ul className="mt-1 space-y-1">
                {!pg ? (
                  <li className="text-warn">⚠ {t.na}</li>
                ) : (
                  <>
                    {(
                      [
                        ["bidding_procurement", pg.bidding_procurement],
                        ["conversations", pg.conversations],
                        ["feedback", pg.feedback],
                        ["users", pg.users],
                      ] as const
                    ).map(([k, v]) => (
                      <li key={k} className="flex justify-between">
                        <span className="text-dim">{k}</span>
                        <span className="text-fg">{num(v)}</span>
                      </li>
                    ))}
                  </>
                )}
              </ul>
            </div>
          )}
          {stats?.qdrant && (
            <div className="mt-3 text-xs">
              <p className="text-faint">qdrant{qd ? ` · ${qd.collection}` : ""}</p>
              <p className="mt-1 text-fg">{qd ? `vectors ${num(qd.vectors)}` : `⚠ ${t.na}`}</p>
            </div>
          )}
          {stats?.neo4j && (
            <div className="mt-3 text-xs">
              <p className="text-faint">neo4j</p>
              {!neo ? (
                <p className="mt-1 text-warn">⚠ {t.na}</p>
              ) : (
                <ul className="mt-1 grid grid-cols-2 gap-x-4 gap-y-1">
                  {Object.entries(neo.labels).map(([label, n]) => (
                    <li key={label} className="flex justify-between">
                      <span className="text-dim">{label}</span>
                      <span className="text-fg">{num(n)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </section>
        <section className={card}>
          <div className="flex items-center justify-between">
            <h3 className={cardHead}><Icon name="console" size={15} className="text-accent" />{t.secLogs}</h3>
            <span className="text-[10px] text-faint">5s · {t.logBuffered(buffered)}</span>
          </div>
          {/* A11 日志过滤（审计：level/q 参数 API 早就有、UI 从未接）；变更即刷 */}
          <div className="mt-2.5 flex items-center gap-2">
            <select
              value={d.logLevel}
              onChange={(e) => { d.setLogLevel(e.target.value); d.refreshLogs(); }}
              className="focus-ring rounded-lg border border-line bg-panel-2 px-2 py-1 text-[11px] text-fg outline-none"
              aria-label={t.logLevel}
            >
              {["DEBUG", "INFO", "WARNING", "ERROR"].map((lv) => (
                <option key={lv} value={lv}>{lv}</option>
              ))}
            </select>
            <input
              value={d.logQuery}
              onChange={(e) => { d.setLogQuery(e.target.value); d.refreshLogs(); }}
              placeholder={t.logKeyword}
              className="focus-ring min-w-0 flex-1 rounded-lg border border-line bg-panel-2 px-2 py-1 text-[11px] text-fg outline-none placeholder:text-faint"
              aria-label={t.logKeyword}
            />
          </div>
          <div className="scroll-slim mt-2 max-h-64 overflow-y-auto rounded-xl border border-line bg-panel-2 p-2">
            {logs.length === 0 ? (
              <p className="py-3 text-center text-xs text-faint">{t.noLogs}</p>
            ) : (
              <ul className="space-y-0.5 font-mono text-[11px] leading-4">
                {logs.map((l, i) => (
                  <li key={i} className="truncate">
                    <span className="text-faint">{l.ts}</span>{" "}
                    <span className={l.level === "ERROR" ? "text-danger" : l.level === "WARNING" ? "text-warn" : "text-dim"}>
                      {l.level}
                    </span>{" "}
                    <span className="text-fg" title={l.message}>{l.message}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>
      </div>

      {/* ⑤管理员动作区 */}
      <div className="mt-4">
        <h3 className="mb-2 text-sm font-semibold text-fg">{t.secActions}</h3>
        <div className="grid gap-4 lg:grid-cols-2">
          <UserAdmin />
          <GuestToggle enabled={guestOn} onChange={d.setGuestOn} />
        </div>
        <div className="mt-3">
          <ConversationAdmin />
        </div>
      </div>

      {/* ⑥深链行 */}
      <div className="mt-4 flex flex-wrap items-center gap-3 border-t border-line pt-3 text-xs text-faint">
        <span>{t.consoleDeepLinks}:</span>
        <a href="http://127.0.0.1:6333/dashboard" target="_blank" rel="noreferrer" className="flex items-center gap-1 text-dim hover:text-accent">
          Qdrant <Icon name="external" size={11} />
        </a>
        <a href="http://127.0.0.1:7474" target="_blank" rel="noreferrer" className="flex items-center gap-1 text-dim hover:text-accent">
          Neo4j browser <Icon name="external" size={11} />
        </a>
        <span className="ml-auto">{loaded ? "" : "…"}</span>
      </div>
    </main>
  );
}
