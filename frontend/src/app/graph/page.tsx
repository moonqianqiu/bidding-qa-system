"use client";

// A17 图谱关系视图（三中心版）：以 标的物 / 供应商 / 采购人 任一类型为中心的一层邻域。
// 布局用 d3-force 一次性算完再由 React 画 SVG（无动画循环，截图稳定）；中心节点钉在中央。
// **点击任一节点 → 以它为新中心重新展开**（可连续钻取）。颜色按节点类型固定。
// 诚实降级：Neo4j 不可用 → 页内提示「不可用」，不画空图。

import { useCallback, useEffect, useRef, useState, type MouseEvent as ReactMouseEvent } from "react";
import {
  forceCenter, forceCollide, forceLink, forceManyBody, forceSimulation,
  type SimulationLinkDatum, type SimulationNodeDatum,
} from "d3-force";
import {
  getGraphEntities, getGraphNeighborhoodGeneral,
  type GraphEntityKind, type GraphGeneral, type GraphNode,
} from "@/lib/api";
import { useI18n, type Dict } from "@/lib/i18n";
import PageHeader from "@/components/PageHeader";
import Icon from "@/components/Icon";

const W = 900;
const H = 560;
const NEIGHBOR_LIMIT = 18; // 每组邻居每批条数（批次小一点，保证标签都读得清）

type SimNode = GraphNode & SimulationNodeDatum;
type SimLink = SimulationLinkDatum<SimNode> & { type: string; weight: number };
type Entity = { label: string; projects: number; amount: number };

const PREFIX: Record<GraphEntityKind, string> = { subject: "sm", supplier: "sup", purchaser: "pur" };

const COLOR: Record<GraphNode["type"], string> = {
  subject: "#6d6afc",
  supplier: "#059669",
  purchaser: "#d97706",
};

function radius(n: GraphNode): number {
  return Math.min(15, 7 + Math.max(n.weight, 1) * 1.8);
}

function short(label: string, max = 9): string {
  return label.length <= max ? label : `${label.slice(0, max - 1)}…`;
}

// 金额按量级换单位（办公耗材类常在万元级，写「0.01 亿」读不出信息）
function money(yuan: number, t: Dict): string {
  return yuan >= 100_000_000
    ? `${(yuan / 100_000_000).toFixed(2)} ${t.unitYi}`
    : `${(yuan / 10_000).toFixed(1)} ${t.unitWan}`;
}

export default function GraphPage() {
  const { t } = useI18n();
  const [kind, setKind] = useState<GraphEntityKind>("subject");
  const [name, setName] = useState("");
  const [entities, setEntities] = useState<Entity[]>([]);
  const [data, setData] = useState<GraphGeneral | null>(null);
  const [points, setPoints] = useState<SimNode[]>([]);
  const [links, setLinks] = useState<SimLink[]>([]);
  const [error, setError] = useState("");
  const [hover, setHover] = useState("");
  const [skip, setSkip] = useState(0); // 邻居分批偏移
  const [history, setHistory] = useState<{ kind: GraphEntityKind; name: string }[]>([]);
  const [zoom, setZoom] = useState(1); // 1=原始；放大看字
  const [pan, setPan] = useState({ x: 0, y: 0 }); // 拖拽平移（viewBox 坐标）
  const svgRef = useRef<SVGSVGElement | null>(null);
  const dragRef = useRef<{ active: boolean; sx: number; sy: number; px: number; py: number; moved: boolean } | null>(null);
  const suppressClick = useRef(false);
  const reqRef = useRef(0);

  const kindLabel: Record<GraphEntityKind, string> = {
    subject: t.graphPickSubject,
    supplier: t.graphLegendSupplier,
    purchaser: t.graphLegendPurchaser,
  };

  const load = useCallback(async (k: GraphEntityKind, nm: string, skipVal = 0) => {
    if (!nm.trim()) return;
    const seq = ++reqRef.current;
    try {
      const res = await getGraphNeighborhoodGeneral(k, nm.trim(), NEIGHBOR_LIMIT, skipVal);
      if (seq !== reqRef.current) return; // 旧请求后到不覆盖新图
      setData(res);
      setSkip(skipVal);
      setError("");
      if (!("nodes" in res) || res.nodes.length <= 1) {
        setPoints([]);
        setLinks([]);
        return;
      }
      const centerId = `${PREFIX[k]}:${nm.trim()}`;
      const ids = new Set(res.nodes.map((n) => n.id));
      const simLinks: SimLink[] = res.edges
        .filter((e) => ids.has(e.source) && ids.has(e.target))
        .map((e) => ({ source: e.source, target: e.target, type: e.type, weight: e.weight }));
      const n = res.nodes.length;
      const nodes: SimNode[] = res.nodes.map((nd, i) => {
        if (nd.id === centerId) return { ...nd, x: W / 2, y: H / 2, fx: W / 2, fy: H / 2 };
        const ang = ((i - 1) / Math.max(1, n - 1)) * Math.PI * 2;
        const rr = 220;
        return { ...nd, x: W / 2 + Math.cos(ang) * rr, y: H / 2 + Math.sin(ang) * rr };
      });
      const sim = forceSimulation(nodes)
        .force("link", forceLink<SimNode, SimLink>(simLinks).id((d) => d.id).distance(175).strength(0.45))
        .force("charge", forceManyBody().strength(-230))
        .force("collide", forceCollide<SimNode>().radius((d) => radius(d) + 26))
        .force("center", forceCenter(W / 2, H / 2).strength(0.02))
        .stop();
      for (let i = 0; i < 360; i += 1) sim.tick();
      setPoints(nodes.map((nd) => ({ ...nd, x: nd.x ?? W / 2, y: nd.y ?? H / 2 })));
      setLinks(simLinks);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, []);

  // 初次进入：拉标的物榜 → 选第一条并画图
  useEffect(() => {
    let alive = true;
    getGraphEntities("subject", 50)
      .then((r) => {
        if (!alive) return;
        if ("entities" in r && r.entities.length) {
          setEntities(r.entities);
          setName(r.entities[0].label);
          void load("subject", r.entities[0].label);
        }
      })
      .catch(() => {});
    return () => { alive = false; };
  }, [load]);

  // 统一导航：换中心（记入历史栈，便于“返回上一个中心”）
  const goTo = (k: GraphEntityKind, nm: string) => {
    if (k !== kind || nm !== name) setHistory((h) => [...h, { kind, name }]);
    setKind(k);
    setName(nm);
    void load(k, nm, 0);
  };

  const goBack = () => {
    if (!history.length) return;
    const prev = history[history.length - 1];
    setHistory(history.slice(0, -1));
    setKind(prev.kind);
    setName(prev.name);
    void load(prev.kind, prev.name, 0);
    getGraphEntities(prev.kind, 50)
      .then((r) => { if ("entities" in r) setEntities(r.entities); })
      .catch(() => {});
  };

  // 用户切换中心类型：拉该类实体榜 → 选第一条并画图
  const changeKind = async (k: GraphEntityKind) => {
    try {
      const r = await getGraphEntities(k, 50);
      if (!("entities" in r)) return;
      setEntities(r.entities);
      const first = r.entities[0]?.label ?? "";
      if (first) goTo(k, first);
      else {
        if (k !== kind) setHistory((h) => [...h, { kind, name }]);
        setKind(k); setName(""); setSkip(0);
        setPoints([]); setLinks([]); setData(null);
      }
    } catch {
      /* 静默：错误由 load 展示 */
    }
  };

  // 点击节点 → 把它变成新中心（换类型 + 换名字），并刷新该类型下拉
  const drill = (k: GraphEntityKind, label: string) => {
    if (k === kind && label === name) return;
    goTo(k, label);
    getGraphEntities(k, 50)
      .then((r) => { if ("entities" in r) setEntities(r.entities); })
      .catch(() => {});
  };

  const byId = new Map(points.map((n) => [n.id, n]));
  const centerId = `${PREFIX[kind]}:${name}`;
  const stats = data && "stats" in data ? data.stats : null;
  const counts = stats?.counts ?? {};
  const unavailable = data !== null && !("stats" in data);
  const neighborTypes = (["supplier", "purchaser", "subject"] as const)
    .filter((tp) => tp !== kind && (counts[tp] ?? 0) > 0);

  const nextBatch = () => { if (stats?.has_more) void load(kind, name, skip + NEIGHBOR_LIMIT); };
  const prevBatch = () => { if (skip > 0) void load(kind, name, Math.max(0, skip - NEIGHBOR_LIMIT)); };

  // 缩放 / 平移（放大看标签；拖拽平移）
  const zoomBy = (d: number) => setZoom((z) => Math.min(3, Math.max(0.5, +(z + d).toFixed(2))));
  const resetView = () => { setZoom(1); setPan({ x: 0, y: 0 }); };
  const onSvgDown = (e: ReactMouseEvent) => {
    dragRef.current = { active: true, sx: e.clientX, sy: e.clientY, px: pan.x, py: pan.y, moved: false };
  };
  const onSvgMove = (e: ReactMouseEvent) => {
    const d = dragRef.current;
    if (!d?.active) return;
    const rect = svgRef.current?.getBoundingClientRect();
    const sc = rect ? W / rect.width : 1;
    const dx = (e.clientX - d.sx) * sc;
    const dy = (e.clientY - d.sy) * sc;
    if (Math.abs(dx) + Math.abs(dy) > 4) d.moved = true;
    setPan({ x: d.px + dx, y: d.py + dy });
  };
  const onSvgUp = () => {
    const d = dragRef.current;
    if (d) { d.active = false; if (d.moved) suppressClick.current = true; }
  };

  const inputCls = "focus-ring rounded-xl border border-line bg-panel px-2.5 py-1.5 text-xs text-fg outline-none";

  return (
    <main className="scroll-slim min-h-full flex-1 overflow-y-auto bg-canvas px-6 py-6 text-fg">
      <div className="mx-auto max-w-6xl">
        <PageHeader icon="graph" title={t.graphTitle} subtitle={t.graphSub} backLabel={t.dashBack} />

        <div className="mb-4 flex flex-wrap items-center gap-2">
          <button
            onClick={goBack}
            disabled={history.length === 0}
            title={t.graphBackCenter}
            className="flex items-center gap-1 rounded-xl border border-line px-2.5 py-1.5 text-xs font-medium text-dim transition hover:border-accent/40 hover:bg-accent-soft hover:text-accent disabled:cursor-not-allowed disabled:opacity-40"
          >
            <Icon name="arrow-left" size={13} />
            {t.graphBackCenter}
          </button>
          <label className="text-xs font-medium text-dim" htmlFor="kind-pick">{t.graphPickKind}</label>
          <select
            id="kind-pick"
            value={kind}
            onChange={(e) => void changeKind(e.target.value as GraphEntityKind)}
            className={inputCls}
          >
            {(["subject", "supplier", "purchaser"] as const).map((k) => (
              <option key={k} value={k}>{kindLabel[k]}</option>
            ))}
          </select>

          <label className="text-xs font-medium text-dim" htmlFor="entity-pick">{t.graphPickEntity}</label>
          <select
            id="entity-pick"
            value={entities.some((s) => s.label === name) ? name : ""}
            onChange={(e) => { const v = e.target.value; goTo(kind, v); }}
            className={`${inputCls} max-w-[220px]`}
          >
            {!entities.some((s) => s.label === name) && name && (
              <option value={name}>{name}</option>
            )}
            {entities.map((s) => (
              <option key={s.label} value={s.label}>{s.label}（{s.projects}）</option>
            ))}
          </select>

          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder={t.graphSearchPlaceholder}
            className={`${inputCls} w-56`}
          />
          <button
            onClick={() => goTo(kind, name)}
            className="brand-grad flex items-center gap-1.5 rounded-xl px-3.5 py-1.5 text-xs font-medium text-white shadow-card transition hover:brightness-110"
          >
            <Icon name="graph" size={14} />
            {t.graphLoad}
          </button>
        </div>

        {error && (
          <p className="mb-3 flex items-center gap-1.5 text-xs text-danger"><Icon name="alert" size={13} /> {error}</p>
        )}
        {unavailable && (
          <p className="mb-3 flex items-center gap-1.5 rounded-xl border border-warn/30 bg-warn/10 px-3.5 py-2.5 text-xs text-warn">
            <Icon name="alert" size={14} /> {t.graphUnavailable}
          </p>
        )}

        <div className="grid gap-4 lg:grid-cols-[1fr_300px] lg:items-stretch lg:min-h-[calc(100vh_-_13rem)]">
          <section className="relative flex flex-col rounded-2xl border border-line bg-panel p-2 shadow-card">
            {/* 缩放 / 重置控件 */}
            <div className="absolute right-2 top-2 z-10 flex items-center gap-1 rounded-xl border border-line bg-panel/90 p-1 text-xs shadow-card backdrop-blur">
              <button onClick={() => zoomBy(-0.2)} title={t.graphZoomOut} aria-label={t.graphZoomOut} className="flex h-6 w-6 items-center justify-center rounded-lg text-dim transition hover:bg-panel-2 hover:text-fg">−</button>
              <span className="w-10 text-center tabular-nums text-dim">{Math.round(zoom * 100)}%</span>
              <button onClick={() => zoomBy(0.2)} title={t.graphZoomIn} aria-label={t.graphZoomIn} className="flex h-6 w-6 items-center justify-center rounded-lg text-dim transition hover:bg-panel-2 hover:text-fg">＋</button>
              <button onClick={resetView} title={t.graphZoomReset} aria-label={t.graphZoomReset} className="flex h-6 w-6 items-center justify-center rounded-lg text-dim transition hover:bg-panel-2 hover:text-fg">⟲</button>
            </div>
            <svg ref={svgRef} viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="xMidYMid meet"
                 className="h-[560px] w-full flex-1 cursor-grab active:cursor-grabbing"
                 onMouseDown={onSvgDown} onMouseMove={onSvgMove} onMouseUp={onSvgUp} onMouseLeave={onSvgUp}>
              <g transform={`translate(${W / 2 + pan.x} ${H / 2 + pan.y}) scale(${zoom}) translate(${-W / 2} ${-H / 2})`}>
              {links.map((l, i) => {
                const s = byId.get(typeof l.source === "string" ? l.source : (l.source as SimNode).id);
                const d = byId.get(typeof l.target === "string" ? l.target : (l.target as SimNode).id);
                if (!s || !d) return null;
                const neighbor = s.id === centerId ? d : s;
                const active = hover === s.id || hover === d.id;
                return (
                  <line
                    key={`e${i}`}
                    x1={s.x} y1={s.y} x2={d.x} y2={d.y}
                    stroke={COLOR[neighbor.type]}
                    strokeOpacity={active ? 0.85 : 0.28}
                    strokeWidth={active ? 2.2 : 1 + Math.min(l.weight, 4) * 0.3}
                  />
                );
              })}
              {points.map((n) => {
                const rad = n.id === centerId ? 20 : radius(n);
                return (
                  <g key={n.id}
                     style={{ cursor: "pointer" }}
                     onClick={() => { if (suppressClick.current) { suppressClick.current = false; return; } drill(n.type, n.label); }}
                     onMouseEnter={() => setHover(n.id)}
                     onMouseLeave={() => setHover("")}>
                    <circle cx={n.x} cy={n.y} r={rad} fill={COLOR[n.type]}
                            fillOpacity={hover && hover !== n.id ? 0.45 : 0.9} />
                    {/* 当前批全部标注：分批已把数量压到每组 ≤25，不再按权重隐藏（否则后面的批全是光点） */}
                    <text x={n.x} y={(n.y ?? 0) + rad + 11}
                          textAnchor="middle" fontSize={n.id === centerId ? 12 : 9}
                          fill="currentColor" opacity={hover && hover !== n.id ? 0.55 : 0.9}>
                      {short(n.label)}
                    </text>
                    <title>{`${n.label}\n${t.graphProjects} ${n.weight} · ${t.graphAmount} ${n.amount.toLocaleString()}`}</title>
                  </g>
                );
              })}
              </g>
            </svg>
          </section>

          <aside className="flex flex-col gap-3">
            <div className="rounded-2xl border border-line bg-panel px-4 py-3 text-xs shadow-card">
              <p className="truncate text-[11px] text-faint">{kindLabel[kind]} · {name || "—"}</p>
              <p className="mt-1 text-2xl font-semibold tabular-nums text-fg">
                {stats ? stats.projects.toLocaleString() : "…"}
              </p>
              <p className="text-[11px] text-faint">{t.graphProjects}</p>
              <p className="mt-2 border-t border-line pt-2 text-sm font-medium tabular-nums text-accent">
                {stats ? money(stats.amount, t) : t.na}
              </p>
              <p className="text-[11px] text-faint">{t.graphAmount}</p>
            </div>

            <div className="rounded-2xl border border-line bg-panel px-4 py-3 text-xs shadow-card">
              <p className="flex items-center gap-2">
                <span className="inline-block h-2.5 w-2.5 rounded-full" style={{ backgroundColor: COLOR[kind] }} />
                {kindLabel[kind]} · {t.graphCenter}
              </p>
              {neighborTypes.map((tp) => (
                <p key={tp} className="mt-2 flex items-center gap-2">
                  <span className="inline-block h-2.5 w-2.5 rounded-full" style={{ backgroundColor: COLOR[tp] }} />
                  {kindLabel[tp]} · {stats ? counts[tp] : t.na}
                </p>
              ))}
              {stats?.truncated && <p className="mt-2 text-[11px] text-faint">{t.graphTruncated}</p>}
            </div>

            {stats && (stats.has_more || skip > 0) && (
              <div className="flex items-center justify-between rounded-2xl border border-line bg-panel px-3 py-2 text-xs shadow-card">
                <button
                  disabled={skip <= 0}
                  onClick={prevBatch}
                  className="rounded-lg px-2 py-1 text-dim transition hover:bg-panel-2 hover:text-fg disabled:cursor-not-allowed disabled:opacity-40"
                >
                  ‹ {t.graphPrevBatch}
                </button>
                <span className="text-[11px] tabular-nums text-faint">
                  {t.graphBatch(Math.floor(skip / NEIGHBOR_LIMIT) + 1)}
                </span>
                <button
                  disabled={!stats.has_more}
                  onClick={nextBatch}
                  className="rounded-lg px-2 py-1 text-dim transition hover:bg-panel-2 hover:text-fg disabled:cursor-not-allowed disabled:opacity-40"
                >
                  {t.graphNextBatch} ›
                </button>
              </div>
            )}

            {points.length <= 1 && data && !unavailable && (
              <p className="rounded-2xl border border-line bg-panel px-4 py-3 text-xs text-faint shadow-card">
                {t.graphEmpty}
              </p>
            )}

            <div className="flex-1 rounded-2xl border border-line bg-panel px-4 py-3 text-xs shadow-card">
              <p className="flex items-center gap-1.5 font-semibold text-fg">
                <Icon name="graph" size={14} className="text-accent" />
                {t.graphHowToTitle}
              </p>
              <p className="mt-2 leading-5 text-dim">{t.graphHowToBody}</p>
              <p className="mt-2 leading-5 text-faint">{t.graphHowToClick}</p>
            </div>
          </aside>
        </div>
      </div>
    </main>
  );
}
