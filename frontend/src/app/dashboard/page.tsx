"use client";

// A16 业务数据看板（2026-11-27）：KPI + 按日趋势 + 四类 Top10 + 反馈/发送量。
// 数据源 GET /api/dashboard（后端 30s 缓存，任意登录用户可读——不属 /api/system 管理面）。
// 诚实降级：业务库不可用 → 数据面整节提示「不可用」，**绝不显示 0**（跨层硬约束 1）。
// 图表直接复用 ChartBlock（CSS 条形），不引入图表库依赖。

import { useCallback, useEffect, useState } from "react";
import ChartBlock from "@/components/ChartBlock";
import PageHeader from "@/components/PageHeader";
import Icon from "@/components/Icon";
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
    { label: t.dashAmountTotal, value: kpi ? `${(kpi.amount_total / YI).toFixed(2)} ${t.unitYi}` : t.na },
    { label: t.dashAmountAvg, value: kpi ? `${nf(kpi.amount_avg)} ${t.unitYuan}` : t.na },
    { label: t.dashRegions, value: kpi ? nf(kpi.regions) : t.na },
    { label: t.dashSubjects, value: kpi ? nf(kpi.subjects) : t.na },
    { label: t.dashSuppliers, value: kpi ? nf(kpi.suppliers) : t.na },
  ];

  return (
    <main className="scroll-slim min-h-full flex-1 overflow-y-auto bg-canvas px-6 py-6 text-fg">
      <div className="mx-auto max-w-6xl">
        <PageHeader icon="dashboard" title={t.dashboardTitle} subtitle={t.dashSub} backLabel={t.dashBack} />

        {error && (
          <p className="mb-3 flex items-center gap-1.5 text-xs text-danger">
            <Icon name="alert" size={13} /> {error}
          </p>
        )}
        {data && down && (
          <p className="mb-3 flex items-center gap-1.5 rounded-xl border border-warn/30 bg-warn/10 px-3.5 py-2.5 text-xs text-warn">
            <Icon name="alert" size={14} /> {t.dashUnavailable}
          </p>
        )}

        <div className="grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-6">
          {cards.map((c) => (
            <div key={c.label} className="rounded-xl border border-line bg-panel px-3.5 py-3 shadow-card">
              <p className="text-[11px] text-faint">{c.label}</p>
              <p className="mt-1 truncate text-xl font-semibold tabular-nums text-fg">
                {data ? c.value : "…"}
              </p>
            </div>
          ))}
        </div>

        {data && !down && (
          <>
            <section className="mt-4">
              <ChartBlock
                chart={barSpec("dash:daily", t.dashDaily, data.daily, (r) => r.projects, "int")}
              />
            </section>

            <div className="mt-1 grid gap-3 lg:grid-cols-2">
              <ChartBlock
                chart={barSpec("dash:region", t.dashRegionTop, data.top.region,
                               (r) => r.projects, "int")}
              />
              <ChartBlock
                chart={barSpec("dash:subject", t.dashSubjectTop, data.top.subject,
                               (r) => r.projects, "int")}
              />
              <ChartBlock
                chart={barSpec("dash:purchaser", t.dashPurchaserTop, data.top.purchaser,
                               (r) => r.amount / YI, "float")}
              />
              <ChartBlock
                chart={barSpec("dash:supplier", t.dashSupplierTop, data.top.supplier,
                               (r) => r.amount / YI, "float")}
              />
            </div>
            {/* 异常值注释只出一次（原来两张金额榜各挂一遍） */}
            <p className="mt-2 px-1 text-[11px] text-faint">{t.dashAmountNote}</p>

            <div className="mt-3 grid gap-3 md:grid-cols-2">
              <div className="rounded-xl border border-line bg-panel px-4 py-3 shadow-card">
                <p className="text-[11px] text-faint">{t.dashFeedback}</p>
                <p className="mt-1 flex items-center gap-3 text-xl font-semibold tabular-nums">
                  <span className="flex items-center gap-1 text-ok"><Icon name="thumb-up" size={16} />{nf(data.feedback.up)}</span>
                  <span className="flex items-center gap-1 text-danger"><Icon name="thumb-down" size={16} />{nf(data.feedback.down)}</span>
                </p>
              </div>
              <div className="rounded-xl border border-line bg-panel px-4 py-3 shadow-card">
                <p className="text-[11px] text-faint">{t.dashSends}</p>
                <p className="mt-1 text-xl font-semibold tabular-nums">
                  {nf(data.traffic.sends)}
                  {data.traffic.send_errors > 0 && (
                    <span className="ml-2 text-xs text-warn">5xx {nf(data.traffic.send_errors)}</span>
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
