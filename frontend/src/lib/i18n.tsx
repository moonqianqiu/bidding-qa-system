"use client";

// A1 i18n：中文/English 两档 UI 文案；localStorage bidqa.lang 持久化（默认中文）。
// SSR 首帧恒为中文，挂载后从 localStorage 同步（一次性切换，无 hydration 告警）。
// 注意：回答正文/图表标题属后端内容不走此表；示例问题双语（点击即发，语料仍为中文）。

import { createContext, useContext } from "react";

import { en } from "./i18n/en";
import { zh } from "./i18n/zh";
import type { Dict } from "./i18n/zh";

export type Lang = "zh" | "en";

export type { Dict };

export function tOf(lang: Lang): Dict {
  return lang === "en" ? en : zh;
}

const LANG_KEY = "bidqa.lang";

export function readLang(): Lang {
  try {
    return localStorage.getItem(LANG_KEY) === "en" ? "en" : "zh";
  } catch {
    return "zh";
  }
}

export function saveLang(lang: Lang) {
  try {
    localStorage.setItem(LANG_KEY, lang);
  } catch {
    /* 隐私模式等场景静默 */
  }
}

export type I18n = { lang: Lang; t: Dict; setLang: (l: Lang) => void };

export const LangCtx = createContext<I18n>({ lang: "zh", t: zh, setLang: () => {} });

export function useI18n(): I18n {
  return useContext(LangCtx);
}

/** 后端 status 段名（中文）→ 当前语言文案；未知段名原样展示。 */
export function stageText(stage: string, t: Dict): string {
  const map: Record<string, string> = {
    分析中: t.stageAnalyzing,
    取数中: t.stageFetching,
    规划中: t.stagePlanning,
    自检中: t.stageReflect,
    向您确认: t.stageClarify,
    生成中: t.stageGenerating,
    重新整理: t.stageRewriting,
    降级直答: t.stageDegrade,
    重新生成: t.stageRegenerate,
  };
  return map[stage] ?? stage;
}

/** 工具名 → 当前语言的可读标签；未知工具名原样展示。 */
export function toolLabel(name: string, t: Dict): string {
  switch (name) {
    case "search_knowledge": return t.toolKnowledge;
    case "search_database": return t.toolDatabase;
    case "search_graph": return t.toolGraph;
    case "search_web": return t.toolWeb;
    case "ask_clarification": return t.toolClarify;
    case "check_compliance": return t.toolCompliance;
    default: return name;
  }
}
