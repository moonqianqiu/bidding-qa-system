"use client";

// 消息流面板：空态 hero + 消息列表 + 自动滚底——纯展示件。

import { useEffect, useRef } from "react";
import type { ChatMessage } from "@/lib/types";
import { useI18n } from "@/lib/i18n";
import MessageItem from "@/components/MessageItem";
import Icon from "@/components/Icon";

interface Props {
  messages: ChatMessage[];
  streaming: boolean;
  onFeedback: (m: ChatMessage, rating: "up" | "down") => void;
  onSend?: (text: string) => void;
  onRegenerate?: () => void; // A7：仅最后一条回答可重跑
  healthLabel?: string;
  healthOk?: boolean | null;
}

export default function ChatPanel({ messages, streaming, onFeedback, onSend, onRegenerate, healthLabel, healthOk }: Props) {
  const { t } = useI18n();
  const bottomRef = useRef<HTMLDivElement>(null);
  // 实时步骤增长时也跟随滚动（否则边跑边长的时间线会跑出视口）
  const lastSteps = messages[messages.length - 1]?.steps?.length ?? 0;

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length, streaming, lastSteps]);

  return (
    <div className="scroll-slim flex-1 overflow-y-auto px-4 py-6">
      <div className="mx-auto max-w-3xl space-y-6">
        {!messages.length && (
          <div className="mx-auto flex max-w-xl flex-col items-center pb-8 pt-[8vh] text-center">
            <span className="brand-grad mb-5 flex h-14 w-14 items-center justify-center rounded-2xl text-white shadow-pop">
              <Icon name="sparkles" size={28} />
            </span>
            <h2 className="text-grad text-[28px] font-semibold tracking-tight">{t.heroTitle}</h2>
            <p className="mt-2 max-w-md text-sm leading-6 text-dim">{t.heroSub}</p>

            {healthLabel && (
              <span
                className={`mt-3 inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-[11px] ${
                  healthOk === false
                    ? "border-danger/30 bg-danger/10 text-danger"
                    : "border-line bg-panel text-dim"
                }`}
              >
                <span
                  className={`h-1.5 w-1.5 rounded-full ${
                    healthOk === false ? "bg-danger" : healthOk ? "bg-ok" : "bg-faint"
                  }`}
                />
                {healthLabel.replace(/^●\s*/, "")}
              </span>
            )}

            {onSend && (
              <div className="mt-7 grid w-full gap-2.5 text-left sm:grid-cols-1">
                {t.examples.map((example, i) => (
                  <button
                    key={example}
                    onClick={() => onSend(example)}
                    className="group flex items-center gap-3 rounded-2xl border border-line bg-panel px-4 py-3 text-left shadow-card transition hover:-translate-y-0.5 hover:border-accent/40 hover:shadow-pop"
                  >
                    <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-accent-soft text-accent">
                      <Icon name={(["flask", "shield", "database"] as const)[i % 3]} size={16} />
                    </span>
                    <span className="min-w-0 flex-1 truncate text-[13px] text-dim group-hover:text-fg">
                      {example}
                    </span>
                    <Icon name="chevron-right" size={16} className="shrink-0 text-faint transition group-hover:translate-x-0.5 group-hover:text-accent" />
                  </button>
                ))}
              </div>
            )}
          </div>
        )}
        {messages.map((m, i) => (
          <MessageItem
            key={m.id}
            message={m}
            onFeedback={onFeedback}
            onRegenerate={
              onRegenerate && !streaming && i === messages.length - 1 && m.role === "assistant"
                ? onRegenerate
                : undefined
            }
          />
        ))}
        <div ref={bottomRef} />
      </div>
    </div>
  );
}
