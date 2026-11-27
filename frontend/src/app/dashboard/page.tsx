"use client";

// A16 业务数据看板（2026-11-27）：KPI + 按日趋势 + 四类 Top10 + 反馈/发送量。
// 数据源 GET /api/dashboard（后端 30s 缓存，任意登录用户可读——不属 /api/system 管理面）。
// 诚实降级：业务库不可用 → 数据面整节提示「不可用」，**绝不显示 0**（跨层硬约束 1）。
// 图表直接复用 ChartBlock（CSS 条形），不引入图表库依赖。

import { useCallback, useEffect, useState } from "react";
import ChartBlock from "@/components/ChartBlock";
import { getDashboard, type Dashboard, type DashRow } from "@/lib/api";
import { useI18n } from "@/lib/i18n";

const YI = 100_000_000; // 元 → 亿元（金额榜用亿为单位，否则条形上的数字是十位长串）

const nf = (n: number) => n.toLocaleString();

function barSpec(id: string, title: string, rows: DashRow[], pick: (r: DashRow) => number,
                 format: "int" | "float") {
  return {
    id, kind: "bar" as const, title, format, max: null,
    items: rows.map((r) => ({ label: r.label, value: pick(r) })),
  };
}

export default function DashboardPage() {
  const { t } = useI18n();
  const [data, setData] = useState<Dashboard | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      setData(await getDashboard());
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), 30_000);
    return () => clearInterval(timer);
  }, [load]);

  const kpi = data?.kpi && "projects" in data.kpi ? data.kpi : null;
  const down = !data || !kpi;

  const cards = [
    { label: t.dashProjects, value: kpi ? nf(kpi.projects) : t.na },
    { label: t.dashAmountTotal, value: kpi ? `${(kpi.amount_total / YI).toFixed(2)} 亿` : t.na },
    { label: t.dashAmountAvg, value: kpi ? `${nf(kpi.amount_avg)} 元` : t.na },
    { label: t.dashRegions, value: kpi ? nf(kpi.regions) : t.na },
    { label: t.dashSubjects, value: kpi ? nf(kpi.subjects) : t.na },
    { label: t.dashSuppliers, value: kpi ? nf(kpi.suppliers) : t.na },
  ];

  return (
    <main className="min-h-full flex-1 overflow-y-auto bg-base px-6 py-6 text-fg">
      <div className="mx-auto max-w-6xl">
        <header className="mb-4 flex flex-wrap items-center gap-3">
          <h1 className="text-lg font-semibold">▤ {t.dashboardTitle}</h1>
          <a href="/" className="text-xs text-dim underline-offset-2 hover:text-fg hover:underline">
            ← {t.dashBack}
          </a>
          <span className="ml-auto text-[11px] text-faint">{t.dashSub}</span>
        </header>

        {error && <p className="mb-3 text-xs text-red-600 dark:text-red-300">{error}</p>}
        {data && down && (
          <p className="mb-3 rounded-lg border border-amber-700/40 bg-amber-950/20 px-3 py-2 text-xs text-amber-700 dark:text-amber-300">
            {t.dashUnavailable}
          </p>
        )}

        <div className="grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-6">
          {cards.map((c) => (
            <div key={c.label} className="rounded-xl border border-line bg-panel px-3 py-2.5">
              <p className="text-[11px] text-dim">{c.label}</p>
              <p className="mt-1 truncate text-xl font-semibold tabular-nums">
                {data ? c.value : "…"}
              </p>
            </div>
          ))}
        </div>

        {data && !down && (
          <>
            <section className="mt-4 rounded-xl border border-line bg-panel p-4">
              <ChartBlock
                chart={barSpec("dash:daily", t.dashDaily, data.daily, (r) => r.projects, "int")}
              />
            </section>

            <div className="mt-4 grid gap-4 lg:grid-cols-2">
              <section className="rounded-xl border border-line bg-panel p-4">
                <ChartBlock
                  chart={barSpec("dash:region", t.dashRegionTop, data.top.region,
                                 (r) => r.projects, "int")}
                />
              </section>
              <section className="rounded-xl border border-line bg-panel p-4">
                <ChartBlock
                  chart={barSpec("dash:subject", t.dashSubjectTop, data.top.subject,
                                 (r) => r.projects, "int")}
                />
              </section>
              <section className="rounded-xl border border-line bg-panel p-4">
                <ChartBlock
                  chart={barSpec("dash:purchaser", t.dashPurchaserTop, data.top.purchaser,
                                 (r) => r.amount / YI, "float")}
                />
                <p className="mt-2 text-[11px] text-faint">{t.dashAmountNote}</p>
              </section>
              <section className="rounded-xl border border-line bg-panel p-4">
                <ChartBlock
                  chart={barSpec("dash:supplier", t.dashSupplierTop, data.top.supplier,
                                 (r) => r.amount / YI, "float")}
                />
                <p className="mt-2 text-[11px] text-faint">{t.dashAmountNote}</p>
              </section>
            </div>

            <div className="mt-4 grid gap-3 md:grid-cols-3">
              <div className="rounded-xl border border-line bg-panel px-3 py-2.5">
                <p className="text-[11px] text-dim">{t.dashFeedback}</p>
                <p className="mt-1 text-xl font-semibold tabular-nums">
                  👍 {nf(data.feedback.up)} · 👎 {nf(data.feedback.down)}
                </p>
              </div>
              <div className="rounded-xl border border-line bg-panel px-3 py-2.5">
                <p className="text-[11px] text-dim">{t.dashSends}</p>
                <p className="mt-1 text-xl font-semibold tabular-nums">
                  {nf(data.traffic.sends)}
                  {data.traffic.send_errors > 0 && (
                    <span className="ml-2 text-xs text-amber-600 dark:text-amber-400">
                      5xx {nf(data.traffic.send_errors)}
                    </span>
                  )}
                </p>
                <p className="mt-1 text-[11px] text-faint">{t.dashSendsNote}</p>
              </div>
            </div>
          </>
        )}
      </div>
    </main>
  );
}
