"use client";

// A1 设置对话框：外观（深/浅/跟随系统）+ 语言（中/英）。
// 全部受控于页面状态：点击即改全局并持久化（绝不"只改设置框自己"）。

import { useEffect } from "react";
import { useI18n } from "@/lib/i18n";
import Icon, { type IconName } from "./Icon";

export type ThemeMode = "dark" | "light" | "system";

const THEMES: { mode: ThemeMode; icon: IconName }[] = [
  { mode: "dark", icon: "moon" },
  { mode: "light", icon: "sun" },
  { mode: "system", icon: "monitor" },
];

const seg = "flex gap-1 rounded-xl border border-line bg-panel-2 p-1";
const segItem = (active: boolean) =>
  `flex flex-1 items-center justify-center gap-1.5 rounded-lg px-2 py-1.5 text-xs font-medium transition ${
    active ? "brand-grad text-white shadow-sm" : "text-dim hover:text-fg"
  }`;

export default function SettingsDialog({
  themeMode,
  onTheme,
  onClose,
}: {
  themeMode: ThemeMode;
  onTheme: (mode: ThemeMode) => void;
  onClose: () => void;
}) {
  const { lang, t, setLang } = useI18n();

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4 backdrop-blur-sm"
      onClick={onClose}
    >
      <div
        className="w-full max-w-sm rounded-2xl border border-line bg-panel p-5 shadow-pop"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between">
          <h3 className="flex items-center gap-2 text-sm font-semibold text-fg">
            <Icon name="settings" size={16} className="text-accent" />
            {t.settingsTitle}
          </h3>
          <button
            onClick={onClose}
            className="rounded-lg p-1 text-faint transition hover:bg-panel-2 hover:text-fg"
            title="✕"
            aria-label="close"
          >
            <Icon name="x" size={16} />
          </button>
        </div>
        <div className="mt-5 space-y-4">
          <section>
            <p className="mb-2 text-xs font-medium text-faint">{t.appearance}</p>
            <div className={seg}>
              {THEMES.map(({ mode, icon }) => (
                <button key={mode} onClick={() => onTheme(mode)} className={segItem(themeMode === mode)}>
                  <Icon name={icon} size={14} />
                  {mode === "dark" ? t.themeDark : mode === "light" ? t.themeLight : t.themeSystem}
                </button>
              ))}
            </div>
          </section>
          <section>
            <p className="mb-2 text-xs font-medium text-faint">{t.language}</p>
            <div className={seg}>
              {(["zh", "en"] as const).map((l) => (
                <button key={l} onClick={() => setLang(l)} className={segItem(lang === l)}>
                  {l === "zh" ? t.langZh : t.langEn}
                </button>
              ))}
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}
