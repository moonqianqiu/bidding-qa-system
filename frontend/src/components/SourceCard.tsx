"use client";

// A5 来源卡片：来源条目 + 相关度条 + 外链安全（target=_blank + rel）；文案随语言设置。

import type { SourceItem } from "@/lib/types";
import { useI18n } from "@/lib/i18n";
import Icon from "./Icon";

function scorePercent(score: number | null | undefined): number | null {
  if (score === null || score === undefined) return null;
  const pct = Math.round(score * 100);
  return Math.max(0, Math.min(100, pct));
}

export default function SourceCard({ source, index }: { source: SourceItem; index: number }) {
  const { t } = useI18n();
  const pct = scorePercent(source.score);
  const isWeb = source.source_type === "web";
  return (
    <div className="rounded-xl border border-line bg-panel-2/60 p-3 text-xs transition hover:border-line-strong">
      <div className="flex items-center justify-between gap-2">
        <span className="flex min-w-0 items-center gap-2">
          <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-lg bg-accent-soft text-[10px] font-semibold text-accent">
            {index + 1}
          </span>
          <span className="shrink-0 rounded-md bg-panel px-1.5 py-0.5 text-[10px] text-dim ring-1 ring-line">
            {source.source_type || t.sourceFallback}
          </span>
          <span className="truncate font-medium text-fg" title={source.title}>
            {source.title || t.untitledSource}
          </span>
        </span>
        {pct !== null && (
          <span className="shrink-0 text-[10px] tabular-nums text-dim">
            {t.relevance} {pct}%
          </span>
        )}
      </div>
      {pct !== null && (
        <div className="mt-2 h-1 w-full overflow-hidden rounded-full bg-line">
          <div
            className="brand-grad h-full rounded-full"
            style={{ width: `${pct}%` }}
          />
        </div>
      )}
      <p className="mt-2 line-clamp-3 whitespace-pre-wrap leading-5 text-dim">{source.text}</p>
      <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[10px] text-faint">
        {source.ref && <span>{t.clause} {source.ref}</span>}
        {source.page != null && <span>{t.page(source.page)}</span>}
        {source.meta?.award_amount != null && (
          <span>{t.amount} {Number(source.meta.award_amount).toLocaleString()} {t.amountUnit}</span>
        )}
        {source.url && (
          <a
            href={source.url}
            target="_blank"
            rel="noopener noreferrer nofollow"
            className="ml-auto flex items-center gap-0.5 text-accent hover:underline"
          >
            {t.openLink.replace(/\s*↗$/, "")}
            <Icon name="external" size={11} />
          </a>
        )}
        {isWeb && <span className="ml-auto text-faint">{t.webResult}</span>}
      </div>
    </div>
  );
}
