"use client";

// A6 图表渲染：bar（CSS 横向条，max 量程遵守）/ kpi 数字卡；无数据不出图（服务端已收口）。

import type { ChartSpec } from "@/lib/types";
import InfoDot from "./InfoDot";

function fmt(n: number, format?: string): string {
  if (format === "ratio") return `${Math.round(n * 100)}%`;
  if (format === "float") return n.toFixed(2);
  return Math.round(n).toLocaleString();
}

export default function ChartBlock({ chart, titleTip }: { chart: ChartSpec; titleTip?: string }) {
  if (!chart.items?.length) return null; // 无数据不出图（A6）

  if (chart.kind === "kpi") {
    const item = chart.items[0];
    return (
      <div className="my-3 rounded-2xl border border-line bg-panel p-4 shadow-card">
        <p className="flex items-center gap-1.5 text-xs font-medium text-dim">
          {chart.title}
          {titleTip && <InfoDot text={titleTip} />}
        </p>
        <p className="text-grad mt-1 text-3xl font-semibold tabular-nums">
          {fmt(item.value, chart.format)}
        </p>
      </div>
    );
  }

  const max = chart.max ?? Math.max(...chart.items.map((i) => i.value), 1); // max 量程遵守
  return (
    <div className="my-3 rounded-2xl border border-line bg-panel p-4 shadow-card">
      <p className="flex items-center gap-1.5 text-xs font-semibold text-fg">
        {chart.title}
        {titleTip && <InfoDot text={titleTip} />}
      </p>
      <div className="mt-3 space-y-2">
        {chart.items.map((item) => {
          const pct = Math.max(3, Math.round((item.value / (max || 1)) * 100));
          return (
            <div key={item.label} className="flex items-center gap-2.5 text-xs">
              <span className="w-28 shrink-0 truncate text-right text-dim" title={item.label}>
                {item.label}
              </span>
              <div className="h-5 flex-1 overflow-hidden rounded-md bg-panel-2 ring-1 ring-inset ring-line/70">
                <div
                  className="brand-grad flex h-full items-center justify-end rounded-md pr-2"
                  style={{ width: `${pct}%` }}
                >
                  <span className="text-[10px] font-semibold text-white/95">
                    {fmt(item.value, chart.format)}
                  </span>
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
