"use client";

// A3 输入区：IME 组词防误发 + 联网/按文档解析开关。
// 深浅色/语言收进设置对话框，入口在侧栏左下角（用户指定布局，不放输入区）。
// 图片上传（v2.3 双通道）：选图只建档、发送时才解析（useImageAttachment）；
// 「+」仅 vision 就绪时显示（capabilities.vision），按文档解析开关仅 OCR 就绪时显示。

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useI18n, type Dict } from "@/lib/i18n";
import type { Attachment, FileAttachment } from "@/lib/types";
import type { Providers } from "@/lib/api";
import type { DocMode } from "@/features/chat/useImageAttachment";
import Icon from "./Icon";

const TA_MAX_PX = 128; // 多行长高上限（≈5 行，用户拍板「最多也不要太大」）

export default function Composer({
  disabled,
  webEnabled,
  webReady,
  visionReady,
  visionOcrReady,
  attachReady,
  attachLimit,
  attachments,
  fileAttachments,
  preparing,
  docMode,
  onToggleWeb,
  onToggleDocMode,
  onPickFiles,
  onRemoveImage,
  onRemoveFile,
  onFileRange,
  onFileRangeText,
  showIngestLink,
  onSend,
  onStop,
  streaming,
  providers,
  provider,
  onProvider,
}: {
  disabled?: boolean;
  webEnabled: boolean;
  webReady: boolean;
  visionReady: boolean;
  visionOcrReady: boolean;
  attachReady: boolean;           // 非游客：文件上传始终可用（图片另由 visionReady 门控）
  attachLimit: number;            // 图片+文件合计上限（health 下发）
  attachments: Attachment[];      // 图片附件（可多张，与文件合计 ≤3）
  fileAttachments: FileAttachment[];
  preparing: boolean;
  docMode: DocMode;
  onToggleWeb: () => void;
  onToggleDocMode: () => void;
  onPickFiles: (files: File[]) => void;
  onRemoveImage: (id: string) => void;
  onRemoveFile: (id: string) => void;
  onFileRange: (id: string, range: string) => void;
  onFileRangeText: (id: string, range: string) => void;
  showIngestLink?: boolean;       // 管理员：失败/截断时给「去入库」链接
  onSend: (text: string) => void;
  onStop: () => void;
  streaming: boolean;
  providers: Providers | null;
  provider: string;
  onProvider: (name: string) => void;
}) {
  const { t } = useI18n();
  const [text, setText] = useState("");
  const [grown, setGrown] = useState(false); // 多行长高态：右侧按钮横排→纵向叠放
  const composingRef = useRef(false); // IME 组词中不触发发送
  const fileRef = useRef<HTMLInputElement>(null);
  const taRef = useRef<HTMLTextAreaElement>(null);

  // 自动长高：内容变化时按 scrollHeight 伸展，封顶 TA_MAX_PX（超出内部滚动）；
  // 超过一行高（按钮 36px）即视为多行，切换右侧按钮布局
  useLayoutEffect(() => {
    const el = taRef.current;
    if (!el) return;
    el.style.height = "auto";
    const h = Math.min(el.scrollHeight, TA_MAX_PX);
    el.style.height = `${h}px`;
    setGrown(h > 44);
  }, [text]);

  const submit = () => {
    const value = text.trim();
    const filesParsing = fileAttachments.some((f) => f.status === "parsing");
    if (!value || disabled || streaming || preparing || filesParsing) return;
    onSend(value);
    setText("");
  };
  const attachFull = attachments.length + fileAttachments.length >= attachLimit;

  return (
    <div className="border-t border-line bg-base/85 px-3 py-3 backdrop-blur-md">
      <div className="mx-auto max-w-3xl">
        {(preparing || attachments.length > 0 || fileAttachments.length > 0) && (
          <div className="mb-2 flex flex-wrap items-center gap-1.5 px-1 text-[11px]">
            {preparing && (
              <span className="flex items-center gap-1.5 text-faint">
                <Icon name="image" size={13} />
                {t.analyzing}
              </span>
            )}
            {attachments.map((a) => (
              <span
                key={a.id}
                title={a.error ? t.visionError : a.name}
                className={`inline-flex max-w-full items-center gap-1.5 rounded-full border px-2.5 py-1 ${
                  a.error ? "border-danger/40 bg-danger/10 text-danger" : "border-line bg-panel-2 text-dim"
                }`}
              >
                <Icon name="image" size={12} className="shrink-0" />
                <span className="max-w-64 truncate">
                  {a.error ? t.visionError : a.name}
                </span>
                <button
                  onClick={() => onRemoveImage(a.id)}
                  aria-label={t.remove}
                  className="text-faint hover:text-fg"
                >
                  <Icon name="x" size={12} />
                </button>
              </span>
            ))}
            {fileAttachments.map((f) => (
              <FileChip
                key={f.id}
                file={f}
                t={t}
                showIngest={!!showIngestLink}
                onRemove={onRemoveFile}
                onRange={onFileRange}
                onRangeText={onFileRangeText}
              />
            ))}
          </div>
        )}
        <div className="flex items-end gap-2 rounded-2xl border border-line bg-panel p-1.5 shadow-card transition focus-within:border-accent/50 focus-within:ring-2 focus-within:ring-accent/20">
          <textarea
            ref={taRef}
            value={text}
            onChange={(e) => setText(e.target.value)}
            onCompositionStart={() => (composingRef.current = true)}
            onCompositionEnd={() => (composingRef.current = false)}
            onKeyDown={(e) => {
              // IME 防误发：组词中的 Enter 不发送
              if (e.key === "Enter" && !e.shiftKey && !composingRef.current) {
                e.preventDefault();
                submit();
              }
            }}
            rows={1}
            maxLength={4000}
            placeholder={t.placeholder}
            className="scroll-slim flex-1 resize-none bg-transparent px-2 py-1.5 text-sm text-fg outline-none placeholder:text-faint"
          />
          {/* 多行时纵排（加号在发送头上），单行时横排；items-stretch 让加号与发送同宽 */}
          <div
            className={
              grown
                ? "flex shrink-0 flex-col items-stretch gap-1.5"
                : "flex shrink-0 items-center gap-1.5"
            }
          >
            {attachReady && (
              <>
                <button
                  onClick={() => fileRef.current?.click()}
                  disabled={disabled || streaming || preparing || attachFull}
                  title={attachFull ? t.attachLimitHint
                    : visionReady ? t.attach : t.attachFiles}
                  aria-label={t.attachFiles}
                  className={`flex shrink-0 items-center justify-center rounded-xl border border-line py-2 text-dim transition hover:border-accent/40 hover:text-accent disabled:cursor-not-allowed disabled:opacity-40 ${
                    grown ? "w-full" : "w-9"
                  }`}
                >
                  <Icon name="plus" size={16} />
                </button>
                <input
                  ref={fileRef}
                  type="file"
                  multiple
                  accept={visionReady ? "image/*,.pdf,.txt,.md" : ".pdf,.txt,.md"}
                  className="hidden"
                  onChange={(e) => {
                    const picked = Array.from(e.target.files ?? []);
                    if (picked.length) onPickFiles(picked);
                    e.target.value = ""; // 同名文件可重复选择
                  }}
                />
              </>
            )}
            {streaming ? (
              <button
                onClick={onStop}
                className="flex shrink-0 items-center justify-center gap-1.5 rounded-xl bg-danger px-4 py-2 text-sm font-medium text-white transition hover:opacity-90"
              >
                <Icon name="stop" size={14} />
                {t.stop}
              </button>
            ) : (
              <button
                onClick={submit}
                disabled={disabled || !text.trim()}
                className="brand-grad flex shrink-0 items-center justify-center gap-1.5 rounded-xl px-4 py-2 text-sm font-medium text-white shadow-card transition hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-40"
              >
                <Icon name="send" size={15} />
                {t.send}
              </button>
            )}
          </div>
        </div>
        {/* 底栏三段：左=联网/解析开关 · 中=当前模型(点击切换) · 右=字数 */}
        <div className="mt-1.5 grid grid-cols-3 items-center gap-2 px-1 text-[11px]">
          <div className="flex min-w-0 items-center gap-3">
            {webReady && (
              <Toggle icon="globe" label={t.webSearch} on={webEnabled} onChange={onToggleWeb} />
            )}
            {visionOcrReady && attachments.length > 0 && (
              <Toggle
                icon="image"
                label={t.parseAsDoc}
                hint={t.parseAsDocHint}
                on={docMode === "ocr"}
                onChange={onToggleDocMode}
              />
            )}
          </div>
          <div className="flex min-w-0 justify-center">
            <ModelSwitch providers={providers} provider={provider} onProvider={onProvider} />
          </div>
          <div className="flex justify-end">
            <span className="tabular-nums text-faint">{text.length}/4000</span>
          </div>
        </div>
      </div>
    </div>
  );
}

function FileChip({
  file, t, showIngest, onRemove, onRange, onRangeText,
}: {
  file: FileAttachment;
  t: Dict;
  showIngest: boolean;
  onRemove: (id: string) => void;
  onRange: (id: string, range: string) => void;
  onRangeText: (id: string, range: string) => void;
}) {
  const used = file.pagesUsed ?? [];
  const pages = used.length > 1 ? `${used[0]}-${used[used.length - 1]}` : `${used[0] ?? ""}`;
  const isFullText = file.pagesTotal === 1 && used[0] === 1;
  const reason = file.reason === "unsupported_type" ? t.fileUnsupported
    : file.reason === "too_large" ? t.fileTooLarge
    : file.reason === "scanned_pdf" || file.reason === "no_text" ? t.fileScanned
    : t.fileError;
  const warn = file.status === "error" || file.status === "needs_range";
  const canIngest = showIngest
    && (file.status === "error" || file.status === "needs_range" || file.truncated);
  return (
    <span
      title={file.error || file.name}
      className={`inline-flex max-w-full items-center gap-1.5 rounded-full border px-2.5 py-1 ${
        warn ? "border-danger/40 bg-danger/10 text-danger" : "border-line bg-panel-2 text-dim"
      }`}
    >
      <Icon name="database" size={12} className="shrink-0" />
      <span className="max-w-44 truncate">{file.name}</span>
      {file.status === "parsing" && <span className="text-faint">{t.fileParsing}</span>}
      {file.status === "ready" && (
        <span className="text-faint">
          {file.truncated && <span className="text-danger">{t.fileTruncated} </span>}
          {t.filePages}: {isFullText ? t.fileFullText : `${pages}/${file.pagesTotal}`}
          {file.ocrPages?.length ? ` · ${t.fileOcrPages} ${file.ocrPages.length}` : ""}
          {file.ocrSkipped?.length ? ` · ${t.fileOcrSkipped} ${file.ocrSkipped.length}` : ""}
        </span>
      )}
      {file.status === "needs_range" && (
        <>
          <span className="text-danger">
            {t.fileNeedsRange}（{t.fileTotal} {file.pagesTotal}）
          </span>
          <input
            value={file.pageRange}
            onChange={(e) => onRangeText(file.id, e.target.value)}
            placeholder={t.fileRangePlaceholder}
            className="w-16 rounded border border-line bg-panel px-1 py-0.5 text-[10px] text-fg outline-none"
          />
          <button onClick={() => onRange(file.id, file.pageRange)} className="text-accent">
            {t.fileParse}
          </button>
        </>
      )}
      {file.status === "error" && <span className="text-danger">{reason}</span>}
      {canIngest && (
        <a href="/system/ingest" className="text-accent underline">
          {t.goIngest}
        </a>
      )}
      <button
        onClick={() => onRemove(file.id)}
        aria-label={t.remove}
        className="text-faint hover:text-fg"
      >
        <Icon name="x" size={12} />
      </button>
    </span>
  );
}

function Toggle({ icon, label, hint, on, onChange }: {
  icon: "globe" | "image";
  label: string;
  hint?: string;
  on: boolean;
  onChange: () => void;
}) {
  return (
    <button
      onClick={onChange}
      title={hint}
      className={`flex items-center gap-1.5 rounded-full px-1 py-0.5 transition ${on ? "text-accent" : "text-dim hover:text-fg"}`}
    >
      <span className={`relative inline-flex h-4 w-7 items-center rounded-full transition ${on ? "bg-accent" : "bg-line-strong"}`}>
        <span className={`absolute h-3 w-3 rounded-full bg-white shadow-sm transition-all ${on ? "left-3.5" : "left-0.5"}`} />
      </span>
      <Icon name={icon} size={12} />
      {label}
    </button>
  );
}

function ModelSwitch({
  providers, provider, onProvider,
}: {
  providers: Providers | null;
  provider: string;
  onProvider: (name: string) => void;
}) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  if (!providers) return null; // 游客/未拉到档位：不显示
  const defLabel = providers.default_label || providers.default_model || "—";
  const cur = provider ? providers.profiles.find((p) => p.name === provider) : null;
  // 显示优先级：别名 > 模型名 > 档名（“直接用模型名”）
  const curLabel = cur ? (cur.label || cur.model || cur.name) : defLabel;
  const options = [
    { value: "", label: defLabel, tag: t.modelDefaultTag },
    ...providers.profiles.map((p) => ({ value: p.name, label: p.label || p.model || p.name, tag: "" })),
  ];
  const canSwitch = providers.profiles.length > 0;

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        onClick={() => canSwitch && setOpen((v) => !v)}
        disabled={!canSwitch}
        title={canSwitch ? t.modelSwitchTitle : curLabel}
        className={`flex max-w-[230px] items-center gap-1 rounded-full border border-line px-2.5 py-0.5 text-[11px] transition ${
          canSwitch ? "text-dim hover:border-accent/40 hover:text-accent" : "cursor-default text-faint"
        }`}
      >
        <span className="shrink-0 text-faint">{t.modelLabel}</span>
        <span className="truncate text-fg">{curLabel}</span>
        {canSwitch && (
          <Icon name="chevron-down" size={12} className={`shrink-0 text-faint transition-transform ${open ? "rotate-180" : ""}`} />
        )}
      </button>
      {open && (
        <div
          role="menu"
          className="absolute bottom-full left-1/2 z-50 mb-1.5 w-56 -translate-x-1/2 overflow-hidden rounded-xl border border-line bg-panel p-1 shadow-pop"
        >
          {options.map((o) => {
            const active = (provider || "") === o.value;
            return (
              <button
                key={o.value || "__default__"}
                role="menuitem"
                onClick={() => { onProvider(o.value); setOpen(false); }}
                className={`flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-[12px] ${
                  active ? "bg-accent-soft font-medium text-accent" : "text-dim hover:bg-panel-2 hover:text-fg"
                }`}
              >
                <span className="min-w-0 flex-1 truncate">{o.label}</span>
                {o.tag && <span className="shrink-0 rounded bg-panel-2 px-1 py-0.5 text-[9px] text-faint">{o.tag}</span>}
                {active && <Icon name="check" size={13} className="shrink-0" />}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
