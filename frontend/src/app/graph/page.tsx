"use client";

// A17 图谱关系视图：以标的物为中心的一层邻域（供应商 WON / 采购人 PROCURED）。
// 布局用 d3-force 一次性算完（300 tick 后冻结）再由 React 画 SVG——不引动画循环，
// 40 个节点规模下确定性更强、截图更稳。颜色按节点类型固定（SVG 用固定 hex，主题无关）。
// 诚实降级：Neo4j 不可用 → 页内提示「不可用」，不画空图冒充实测。

import { useCallback, useEffect, useRef, useState } from "react";
import {
  forceCenter, forceCollide, forceLink, forceManyBody, forceSimulation, forceX, forceY,
  type SimulationLinkDatum, type SimulationNodeDatum,
} from "d3-force";
import {
  getGraphNeighborhood, getGraphSubjects,
  type GraphEdge, type GraphNeighborhood, type GraphNode,
} from "@/lib/api";
import { useI18n } from "@/lib/i18n";

const W = 900;
const H = 520;

type SimNode = GraphNode & SimulationNodeDatum;
type SimLink = SimulationLinkDatum<SimNode> & { type: string; weight: number };

const COLOR: Record<GraphNode["type"], string> = {
  subject: "#0284c7",
  supplier: "#059669",
  purchaser: "#d97706",
};

function radius(n: GraphNode): number {
  if (n.type === "subject") return 20;
  return Math.min(15, 7 + Math.max(n.weight, 1) * 1.8);
}

function short(label: string, max = 9): string {
  return label.length <= max ? label : `${label.slice(0, max - 1)}…`;
}

// 金额按量级换单位（办公耗材类标的物总额常在万元级，写「0.01 亿」读不出信息）
function money(yuan: number): string {
  return yuan >= 100_000_000
    ? `${(yuan / 100_000_000).toFixed(2)} 亿元`
    : `${(yuan / 10_000).toFixed(1)} 万元`;
}

export default function GraphPage() {
  const { t } = useI18n();
  const [subjects, setSubjects] = useState<{ label: string; projects: number }[]>([]);
  const [subject, setSubject] = useState("");
  const [data, setData] = useState<GraphNeighborhood | null>(null);
  const [points, setPoints] = useState<SimNode[]>([]);
  const [links, setLinks] = useState<SimLink[]>([]);
  const [error, setError] = useState("");
  const [hover, setHover] = useState<string>("");
  const reqRef = useRef(0);

  useEffect(() => {
    getGraphSubjects(20)
      .then((r) => {
        if ("subjects" in r && r.subjects.length) {
          setSubjects(r.subjects.map((s) => ({ label: s.label, projects: s.projects })));
          setSubject((cur) => cur || r.subjects[0].label);
        }
      })
      .catch(() => {});
  }, []);

  const load = useCallback(async (name: string) => {
    if (!name.trim()) return;
    const seq = ++reqRef.current;
    try {
      const res = await getGraphNeighborhood(name.trim());
      if (seq !== reqRef.current) return; // 旧请求后到不覆盖新图
      setData(res);
      setError("");
      if (!("nodes" in res) || res.nodes.length <= 1) {
        setPoints([]);
        setLinks([]);
        return;
      }
      const nodes: SimNode[] = res.nodes.map((n, i) => ({
        ...n,
        // 种子位：供应商靠左、采购人靠右、标的物居中——比纯环形更好读（一眼看出两类实体）
        x: n.type === "supplier" ? W * 0.28 : n.type === "purchaser" ? W * 0.72 : W * 0.5,
        y: n.type === "subject" ? H / 2 : H / 2 + ((i % 2 ? 1 : -1) * (12 + i * 3)),
      }));
      const simLinks: SimLink[] = res.edges
        .filter((e: GraphEdge) => nodes.some((n) => n.id === e.source)
          && nodes.some((n) => n.id === e.target))
        .map((e) => ({ source: e.source, target: e.target, type: e.type, weight: e.weight }));
      const sim = forceSimulation(nodes)
        .force("link", forceLink<SimNode, SimLink>(simLinks)
          .id((d) => d.id)
          .distance(130)
          .strength(0.18))
        .force("x", forceX<SimNode>((d) => (d.type === "supplier" ? W * 0.26
          : d.type === "purchaser" ? W * 0.74 : W * 0.5)).strength(0.28))
        .force("y", forceY<SimNode>(H / 2).strength(0.045))
        .force("charge", forceManyBody().strength(-60))
        .force("center", forceCenter(W / 2, H / 2).strength(0.02))
        .force("collide", forceCollide<SimNode>().radius((d) => radius(d) + 20))
        .stop();
      for (let i = 0; i < 400; i += 1) sim.tick();
      setPoints(nodes.map((n) => ({ ...n, x: n.x ?? W / 2, y: n.y ?? H / 2 })));
      setLinks(simLinks);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, []);

  useEffect(() => {
    if (subject) void load(subject);
  }, [subject, load]);

  const byId = new Map(points.map((n) => [n.id, n]));
  const stats = data && "stats" in data ? data.stats : null;
  const unavailable = data !== null && !("stats" in data);

  return (
    <main className="min-h-full flex-1 overflow-y-auto bg-base px-6 py-6 text-fg">
      <div className="mx-auto max-w-6xl">
        <header className="mb-4 flex flex-wrap items-center gap-3">
          <h1 className="text-lg font-semibold">◉ {t.graphTitle}</h1>
          <a href="/" className="text-xs text-dim underline-offset-2 hover:text-fg hover:underline">
            ← {t.dashBack}
          </a>
          <span className="ml-auto text-[11px] text-faint">{t.graphSub}</span>
        </header>

        <div className="mb-3 flex flex-wrap items-center gap-2">
          <label className="text-xs text-dim" htmlFor="subject-pick">{t.graphPickSubject}</label>
          <select
            id="subject-pick"
            value={subjects.some((s) => s.label === subject) ? subject : ""}
            onChange={(e) => setSubject(e.target.value)}
            className="rounded-lg border border-line bg-panel px-2 py-1 text-xs"
          >
            <option value="">—</option>
            {subjects.map((s) => (
              <option key={s.label} value={s.label}>
                {s.label}（{s.projects}）
              </option>
            ))}
          </select>
          <input
            value={subject}
            onChange={(e) => setSubject(e.target.value)}
            placeholder={t.graphSearchPlaceholder}
            className="w-56 rounded-lg border border-line bg-panel px-2 py-1 text-xs outline-none focus:border-sky-700"
          />
          <button
            onClick={() => void load(subject)}
            className="rounded-lg bg-accent px-3 py-1 text-xs font-medium text-white hover:opacity-90"
          >
            {t.graphLoad}
          </button>
        </div>

        {error && <p className="mb-3 text-xs text-red-600 dark:text-red-300">{error}</p>}
        {unavailable && (
          <p className="mb-3 rounded-lg border border-amber-700/40 bg-amber-950/20 px-3 py-2 text-xs text-amber-700 dark:text-amber-300">
            {t.graphUnavailable}
          </p>
        )}

        <div className="grid gap-4 lg:grid-cols-[1fr_240px]">
          <section className="rounded-xl border border-line bg-panel p-2">
            <svg viewBox={`0 0 ${W} ${H}`} className="h-[520px] w-full">
              {links.map((l, i) => {
                const s = byId.get(typeof l.source === "string" ? l.source : (l.source as SimNode).id);
                const d = byId.get(typeof l.target === "string" ? l.target : (l.target as SimNode).id);
                if (!s || !d) return null;
                const active = hover === s.id || hover === d.id;
                return (
                  <line
                    key={`e${i}`}
                    x1={s.x} y1={s.y} x2={d.x} y2={d.y}
                    stroke={l.type === "WON" ? "#059669" : "#d97706"}
                    strokeOpacity={active ? 0.85 : 0.28}
                    strokeWidth={active ? 2.2 : 1 + Math.min(l.weight, 4) * 0.3}
                  />
                );
              })}
              {points.map((n) => (
                <g key={n.id}
                   onMouseEnter={() => setHover(n.id)}
                   onMouseLeave={() => setHover("")}>
                  <circle cx={n.x} cy={n.y} r={radius(n)} fill={COLOR[n.type]}
                          fillOpacity={hover && hover !== n.id ? 0.45 : 0.9} />
                  {/* 标签只给中心与高频节点（weight≥3）及悬停项，否则一圈字全糊在一起 */}
                  {(n.type === "subject" || n.weight >= 3 || hover === n.id) && (
                    <text x={n.x} y={(n.y ?? 0) + radius(n) + 11}
                          textAnchor="middle" fontSize={n.type === "subject" ? 12 : 10}
                          fill="currentColor" opacity={0.85}>
                      {short(n.label)}
                    </text>
                  )}
                  <title>{`${n.label}\n${t.graphProjects} ${n.weight} · ${t.graphAmount} ${n.amount.toLocaleString()}`}</title>
                </g>
              ))}
            </svg>
          </section>

          <aside className="space-y-3">
            <div className="rounded-xl border border-line bg-panel px-3 py-2.5 text-xs">
              <p className="text-[11px] text-dim">{subject || "—"}</p>
              <p className="mt-1 text-2xl font-semibold tabular-nums">
                {stats ? stats.projects.toLocaleString() : "…"}
              </p>
              <p className="text-[11px] text-faint">{t.graphProjects}</p>
              <p className="mt-2 tabular-nums">
                {stats ? money(stats.amount) : t.na}
              </p>
              <p className="text-[11px] text-faint">{t.graphAmount}</p>
            </div>
            <div className="rounded-xl border border-line bg-panel px-3 py-2.5 text-xs">
              <p className="flex items-center gap-1.5">
                <span className="inline-block h-2.5 w-2.5 rounded-full bg-emerald-600" />
                {t.graphLegendSupplier} · {stats ? stats.suppliers : t.na}
              </p>
              <p className="mt-1.5 flex items-center gap-1.5">
                <span className="inline-block h-2.5 w-2.5 rounded-full bg-amber-600" />
                {t.graphLegendPurchaser} · {stats ? stats.purchasers : t.na}
              </p>
              <p className="mt-1.5 flex items-center gap-1.5">
                <span className="inline-block h-2.5 w-2.5 rounded-full bg-sky-600" />
                {t.graphLegendSubject}
              </p>
              {stats?.truncated && <p className="mt-2 text-[11px] text-faint">{t.graphTruncated}</p>}
            </div>
            {points.length <= 1 && data && !unavailable && (
              <p className="rounded-xl border border-line bg-panel px-3 py-2.5 text-xs text-faint">
                {t.graphEmpty}
              </p>
            )}
          </aside>
        </div>
      </div>
    </main>
  );
}
