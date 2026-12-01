"use client";

// 消息渲染：Markdown+表格 / 状态条 / 来源与图表 / 反馈（A7）/ 错误与中断附注。

import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { Components } from "react-markdown";
import { useState } from "react";
import type { ChatMessage, ToolResultSummary } from "@/lib/types";
import { stageText, toolLabel, useI18n, type Dict } from "@/lib/i18n";
import SourceCard from "./SourceCard";
import ChartBlock from "./ChartBlock";
import Icon from "./Icon";

const markdownClass: Components = {
  p: (props) => <p className="my-2 leading-7 first:mt-0 last:mb-0" {...props} />,
  ul: (props) => <ul className="my-2 list-disc space-y-1 pl-5 marker:text-faint" {...props} />,
  ol: (props) => <ol className="my-2 list-decimal space-y-1 pl-5 marker:text-faint" {...props} />,
  li: (props) => <li className="leading-7" {...props} />,
  h1: (props) => <h1 className="mb-2 mt-4 text-lg font-semibold first:mt-0" {...props} />,
  h2: (props) => <h2 className="mb-2 mt-4 text-base font-semibold first:mt-0" {...props} />,
  h3: (props) => <h3 className="mb-1.5 mt-3 text-sm font-semibold first:mt-0" {...props} />,
  table: (props) => (
    <div className="my-3 overflow-x-auto rounded-xl border border-line">
      <table className="w-full text-xs" {...props} />
    </div>
  ),
  th: (props) => (
    <th className="border-b border-line bg-panel-2 px-3 py-2 text-left font-medium text-fg" {...props} />
  ),
  td: (props) => <td className="border-b border-line/60 px-3 py-2 text-dim last:border-0" {...props} />,
  code: (props) => (
    <code
      className="rounded-md bg-accent-soft px-1.5 py-0.5 font-mono text-[0.85em] text-accent"
      {...props}
    />
  ),
  a: (props) => (
    <a
      className="font-medium text-accent underline-offset-2 hover:underline"
      target="_blank"
      rel="noopener noreferrer nofollow"
      {...props}
    />
  ),
  blockquote: (props) => (
    <blockquote className="my-2 border-l-2 border-accent/40 pl-3 text-dim" {...props} />
  ),
};

/** 时间戳（WP4）：ts 存了没渲染过，现在 HH:mm 展示。 */
function fmtTime(ts: number): string {
  try {
    return new Date(ts).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  } catch {
    return "";
  }
}

/** 工具参数摘要（处理过程用）：只列非空键值，长值截断，避免撑破面板。 */
function fmtArgs(args?: Record<string, unknown>): string {
  if (!args) return "";
  const parts: string[] = [];
  for (const [k, v] of Object.entries(args)) {
    if (v == null || v === "") continue;
    let s = typeof v === "string"
      ? v
      : typeof v === "number" || typeof v === "boolean"
        ? String(v)
        : JSON.stringify(v);
    if (s.length > 60) s = s.slice(0, 60) + "…";
    parts.push(`${k}: ${s}`);
  }
  const out = parts.join(" · ");
  return out.length > 140 ? out.slice(0, 140) + "…" : out;
}

/** 实时步骤的结果摘要文案（计数/空/失败）。 */
function resultText(r: ToolResultSummary, t: Dict): string {
  if (!r.ok) return r.error ? `${t.liveFailed}：${r.error}` : t.liveFailed;
  if (r.empty) return t.liveEmpty;
  const parts: string[] = [];
  if (r.sources) parts.push(t.liveSources(r.sources));
  if (r.charts) parts.push(t.liveCharts(r.charts));
  return parts.join(" · ") || t.liveHasResult;
}

/** 工具名 → 图标（未知回落到检索图标）。 */
function toolIconName(name: string): "search" | "database" | "graph" | "globe" | "message" | "shield" {
  switch (name) {
    case "search_database": return "database";
    case "search_graph": return "graph";
    case "search_web": return "globe";
    case "ask_clarification": return "message";
    case "check_compliance": return "shield";
    default: return "search";
  }
}

export default function MessageItem({
  message,
  onFeedback,
  onRegenerate,
}: {
  message: ChatMessage;
  onFeedback?: (message: ChatMessage, rating: "up" | "down") => void;
  onRegenerate?: () => void; // A7：仅最后一条回答由 ChatPanel 传入
}) {
  const [copied, setCopied] = useState(false); // WP4 复制回答：✓ 显示 1.5s 后还原
  const { t } = useI18n();
  const isUser = message.role === "user";

  // WP5b（schema_v=2）：Plan/Reflection 轨迹——执行计划折叠列表 + 已补查徽标。
  const done = message.done;
  const planSteps = Array.isArray(done?.plan_steps) ? done!.plan_steps! : [];
  // 处理过程：逐轮工具调用（done.tool_calls 已是 [{name, arguments}] 的数组的数组）
  const toolRounds = Array.isArray(done?.tool_calls)
    ? done!.tool_calls!.filter((r) => Array.isArray(r) && r.length > 0)
    : [];
  const totalCalls = toolRounds.reduce((n, r) => n + r.length, 0);
  const hasProcess = !!done && !done.clarify && (planSteps.length > 0 || totalCalls > 0);

  const copyAnswer = async () => {
    try {
      await navigator.clipboard.writeText(message.content);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* 剪贴板不可用（非安全上下文等）静默 */
    }
  };

  if (isUser) {
    return (
      <div className="flex flex-col items-end gap-1">
        <div className="brand-grad max-w-[85%] rounded-2xl rounded-br-md px-4 py-2.5 text-sm leading-6 text-white shadow-card">
          {message.content}
        </div>
        <span className="pr-1 text-[10px] text-faint">{fmtTime(message.ts)}</span>
      </div>
    );
  }

  const streaming = !done && !message.error && !message.interrupted;
  const liveSteps = message.steps ?? [];
  const showLive = streaming && liveSteps.length > 0; // 运行中已有工具步骤 → 实时时间线

  return (
    <div className="flex gap-3">
      <span className="brand-grad mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl text-white shadow-card">
        <Icon name="sparkles" size={16} />
      </span>

      <div className="flex min-w-0 flex-1 flex-col gap-2">
        {/* 等待首字：即时出现「思考中/当前阶段」气泡 + 跳动圆点（后端首批事件前的空窗也要有动效） */}
        {streaming && !message.content && !showLive && (
          <div className="flex w-fit items-center gap-2.5 rounded-2xl rounded-tl-md border border-line bg-panel px-4 py-3 shadow-card">
            <span className="flex items-end gap-1" aria-hidden>
              <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-accent [animation-delay:-0.32s]" />
              <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-accent [animation-delay:-0.16s]" />
              <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-accent" />
            </span>
            <span className="text-sm font-medium text-dim">
              {message.statusStage ? stageText(message.statusStage, t) : t.thinking}…
            </span>
          </div>
        )}

        {/* B 实时步骤：运行中即显示「第N轮 工具(参数) → 结果条数」，不用等回答结束 */}
        {showLive && (
          <div className="w-fit max-w-full rounded-xl border border-line bg-panel-2/50 px-3 py-2">
            <div className="mb-1 flex flex-wrap items-center gap-1.5 text-xs font-medium text-dim">
              <Icon name="chevron-down" size={12} className="text-accent" />
              {t.processTitle}
              <span className="font-normal text-faint">· {t.liveRunning}</span>
              {message.statusStage && (
                <span className="ml-1 flex items-center gap-1 text-[11px] text-accent">
                  <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-accent" />
                  {stageText(message.statusStage, t)}…
                </span>
              )}
            </div>
            <div className="space-y-2 border-l-2 border-line pl-3">
              {liveSteps.map((step) => (
                <div key={step.round}>
                  <div className="mb-1 text-[11px] font-medium uppercase tracking-wide text-faint">
                    {t.processRound(step.round)}
                  </div>
                  <ul className="space-y-1">
                    {step.calls.map((call, ci) => {
                      const args = fmtArgs(call.arguments);
                      const res = step.results?.[ci];
                      return (
                        <li key={ci} className="flex items-start gap-1.5 text-xs leading-6 text-dim">
                          <Icon name={toolIconName(call.name)} size={13} className="mt-1 shrink-0 text-accent" />
                          <span className="min-w-0 break-words">
                            <span className="font-medium text-fg">{toolLabel(call.name, t)}</span>
                            {args && (
                              <span className="ml-1.5 font-mono text-[11px] text-faint">{args}</span>
                            )}
                            {res && (
                              <span
                                className={`ml-1.5 text-[11px] ${
                                  !res.ok ? "text-danger" : res.empty ? "text-warn" : "text-ok"
                                }`}
                              >
                                → {resultText(res, t)}
                              </span>
                            )}
                          </span>
                        </li>
                      );
                    })}
                  </ul>
                </div>
              ))}
            </div>
          </div>
        )}

        {hasProcess && (
          <details className="group w-fit max-w-full rounded-xl border border-line bg-panel-2/50 px-3 py-2">
            <summary className="flex w-fit cursor-pointer list-none flex-wrap items-center gap-1.5 text-xs font-medium text-dim transition hover:text-fg [&::-webkit-details-marker]:hidden">
              <Icon name="chevron-right" size={12} className="transition-transform group-open:rotate-90" />
              {t.processTitle}
              {totalCalls > 0 && (
                <span className="font-normal text-faint">· {t.processToolCalls(totalCalls)}</span>
              )}
              {done?.rounds != null && (
                <span className="font-normal text-faint">· {done.rounds} {t.rounds}</span>
              )}
              {done?.hit_cap && <span className="font-normal text-warn">· {t.hitCap}</span>}
            </summary>
            <div className="mt-2 space-y-2.5 border-l-2 border-line pl-3">
              {planSteps.length > 0 && (
                <div>
                  <div className="mb-1 text-[11px] font-medium uppercase tracking-wide text-faint">
                    {t.planTitle}
                  </div>
                  <ol className="list-decimal space-y-0.5 pl-4 text-xs leading-6 text-dim marker:text-faint">
                    {planSteps.map((step, i) => (
                      <li key={i}>{step}</li>
                    ))}
                  </ol>
                </div>
              )}
              {toolRounds.map((calls, ri) => (
                <div key={ri}>
                  <div className="mb-1 text-[11px] font-medium uppercase tracking-wide text-faint">
                    {t.processRound(ri + 1)}
                  </div>
                  <ul className="space-y-1">
                    {calls.map((call, ci) => {
                      const args = fmtArgs(call.arguments);
                      return (
                        <li key={ci} className="flex items-start gap-1.5 text-xs leading-6 text-dim">
                          <Icon name={toolIconName(call.name)} size={13} className="mt-1 shrink-0 text-accent" />
                          <span className="min-w-0 break-words">
                            <span className="font-medium text-fg">{toolLabel(call.name, t)}</span>
                            {args && (
                              <span className="ml-1.5 font-mono text-[11px] text-faint">{args}</span>
                            )}
                          </span>
                        </li>
                      );
                    })}
                  </ul>
                </div>
              ))}
              {done?.reflected && (
                <div className="flex items-start gap-1.5 text-[11px] leading-5 text-faint">
                  <Icon name="refresh" size={12} className="mt-0.5 shrink-0 text-accent/80" />
                  <span>{t.reflectedNote}</span>
                </div>
              )}
            </div>
          </details>
        )}

        {message.content && (
          <div className="rounded-2xl rounded-tl-md border border-line bg-panel px-4 py-3 text-sm text-fg shadow-card">
            <ReactMarkdown remarkPlugins={[remarkGfm]} components={markdownClass}>
              {message.content}
            </ReactMarkdown>
          </div>
        )}

        {message.error && (
          <div className="flex items-start gap-2 rounded-xl border border-danger/30 bg-danger/10 px-3 py-2 text-xs text-danger">
            <Icon name="alert" size={14} className="mt-0.5 shrink-0" />
            <span>{t.errorPrefix}{message.error}</span>
          </div>
        )}
        {message.interrupted && (
          <div className="flex items-center gap-1.5 text-xs text-warn">
            <Icon name="stop" size={12} />
            {t.interrupted.replace(/^⏸\s*/, "")}
          </div>
        )}

        {/* A7：失败/中断的回答也可直接重跑（成功回答的入口在下方操作栏） */}
        {onRegenerate && (message.error || message.interrupted) && (
          <button
            className="flex w-fit items-center gap-1 rounded-lg p-1.5 text-xs text-faint transition hover:bg-panel-2 hover:text-fg"
            title={t.regenerate}
            aria-label={t.regenerate}
            onClick={onRegenerate}
          >
            <Icon name="refresh" size={14} />
            {t.regenerate}
          </button>
        )}

        {!!message.charts?.length && (
          <div className="space-y-2">
            {message.charts.map((chart) => (
              <ChartBlock key={chart.id || chart.title} chart={chart} />
            ))}
          </div>
        )}

        {!!message.sources?.length && (
          <details className="group">
            <summary className="flex w-fit cursor-pointer list-none items-center gap-1.5 rounded-lg px-1.5 py-0.5 text-xs text-dim transition hover:bg-panel-2 hover:text-fg [&::-webkit-details-marker]:hidden">
              <Icon name="chevron-right" size={12} className="transition-transform group-open:rotate-90" />
              {t.sourcesCount(message.sources.length)}
              {done?.tool_name && !done.clarify && (
                <span className="text-faint">
                  · {t.toolPrefix} {done.tool_name}
                </span>
              )}
            </summary>
            <div className="mt-2 space-y-2">
              {message.sources.map((source, i) => (
                <SourceCard key={source.id || i} source={source} index={i} />
              ))}
            </div>
          </details>
        )}

        {done && !done.clarify && (
          <div className="flex flex-wrap items-center gap-1.5 text-xs text-faint">
            {onFeedback && (
              <>
                <button
                  className={`rounded-lg p-1.5 transition hover:bg-panel-2 ${
                    message.feedback === "up" ? "bg-ok/10 text-ok" : "hover:text-fg"
                  }`}
                  title={t.helpful}
                  aria-label={t.helpful}
                  onClick={() => onFeedback(message, "up")}
                >
                  <Icon name="thumb-up" size={14} />
                </button>
                <button
                  className={`rounded-lg p-1.5 transition hover:bg-panel-2 ${
                    message.feedback === "down" ? "bg-danger/10 text-danger" : "hover:text-fg"
                  }`}
                  title={t.unhelpful}
                  aria-label={t.unhelpful}
                  onClick={() => onFeedback(message, "down")}
                >
                  <Icon name="thumb-down" size={14} />
                </button>
              </>
            )}
            {message.content && (
              <button
                className="flex items-center gap-1 rounded-lg p-1.5 transition hover:bg-panel-2 hover:text-fg"
                title={t.copy}
                aria-label={t.copy}
                onClick={copyAnswer}
              >
                <Icon name={copied ? "check" : "copy"} size={14} />
                {copied && <span className="text-ok">{t.copied}</span>}
              </button>
            )}
            {onRegenerate && (
              <button
                className="rounded-lg p-1.5 transition hover:bg-panel-2 hover:text-fg"
                title={t.regenerate}
                aria-label={t.regenerate}
                onClick={onRegenerate}
              >
                <Icon name="refresh" size={14} />
              </button>
            )}
            <span className="ml-0.5">{fmtTime(message.ts)}</span>
            {done.elapsed_ms != null && (
              <span className="flex items-center gap-0.5">
                <Icon name="clock" size={11} />
                {(done.elapsed_ms / 1000).toFixed(1)}s
              </span>
            )}
            {done.trace_id && <span className="font-mono text-[10px]">trace {done.trace_id}</span>}
          </div>
        )}
      </div>
    </div>
  );
}
