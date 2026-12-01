"use client";

// 高级设置（admin-only）：把 .env 做成表单来改。
// 安全：密钥只显示「已配置/未配置」，留空=不修改；后端只回白名单键。
// 生效：保存只写 .env，需重启后端才加载（页面显式提示，不自动重启）。

import { useCallback, useEffect, useMemo, useState } from "react";
import PageHeader from "@/components/PageHeader";
import Icon from "@/components/Icon";
import {
  ApiError, getEnvSettings, updateEnvSettings, type EnvItem, type EnvSettings,
} from "@/lib/api";
import { useI18n, type Dict } from "@/lib/i18n";

function groupTitle(id: string, t: Dict): string {
  if (id.startsWith("profile:")) return `${t.agProfiles} · ${id.slice("profile:".length)}`;
  const map: Record<string, string> = {
    chat: t.agChat, vision: t.agVision, ocr: t.agOcr, judge: t.agJudge,
    embedding: t.agEmbedding, rerank: t.agRerank, qdrant: t.agQdrant,
    neo4j: t.agNeo4j, postgres: t.agPostgres, web: t.agWeb,
    agent: t.agAgent, users: t.agUsers, api: t.agApi, subject: t.agSubject,
    ingest: t.agIngest,
  };
  return map[id] ?? id;
}

function FieldRow({ item, value, onChange, t }: {
  item: EnvItem;
  value: string;
  onChange: (v: string) => void;
  t: Dict;
}) {
  const isSecret = item.kind === "secret";
  const isBool = item.kind === "bool";
  const inputCls =
    "w-full rounded-lg border border-line bg-panel-2 px-2.5 py-1.5 font-mono text-xs text-fg outline-none transition focus:border-accent/50 focus:ring-2 focus:ring-accent/15";
  return (
    <div className="flex flex-col gap-1">
      <div className="flex items-center gap-1.5">
        <span className="font-mono text-[11px] font-medium text-fg">{item.key}</span>
        {item.kind !== "str" && item.kind !== "secret" && (
          <span className="rounded bg-accent-soft px-1 text-[10px] text-accent">{item.kind}</span>
        )}
        {item.optional && <span className="text-[10px] text-faint">· {t.advancedOptional}</span>}
      </div>
      {isBool ? (
        <select
          className={inputCls}
          value={value}
          onChange={(e) => onChange(e.target.value)}
        >
          <option value="">{t.advancedDefault}</option>
          <option value="true">true</option>
          <option value="false">false</option>
        </select>
      ) : (
        <input
          type={isSecret ? "password" : "text"}
          className={inputCls}
          value={value}
          autoComplete="off"
          spellCheck={false}
          placeholder={
            isSecret
              ? (item.is_set ? t.advancedSecretSet : t.advancedSecretUnset)
              : (item.optional ? t.advancedOptional : "")
          }
          onChange={(e) => onChange(e.target.value)}
        />
      )}
    </div>
  );
}

export default function SystemSettingsPage() {
  const { t } = useI18n();
  const [data, setData] = useState<EnvSettings | null>(null);
  const [values, setValues] = useState<Record<string, string>>({});
  const [initial, setInitial] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [forbidden, setForbidden] = useState(false);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState("");
  const [restartPending, setRestartPending] = useState(false);

  const applyData = useCallback((d: EnvSettings) => {
    setData(d);
    setRestartPending(!!d.restart_pending);
    const init: Record<string, string> = {};
    for (const it of d.items) init[it.key] = it.kind === "secret" ? "" : (it.value ?? "");
    setValues(init);
    setInitial(init);
  }, []);

  const load = useCallback(async () => {
    setLoading(true); setError(""); setForbidden(false);
    try {
      applyData(await getEnvSettings());
      setNotice("");
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) setForbidden(true);
      else setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [applyData]);

  useEffect(() => { void load(); }, [load]);

  const dirtyKeys = useMemo(
    () => Object.entries(values)
      .filter(([k, v]) => v !== (initial[k] ?? ""))
      .map(([k]) => k),
    [values, initial],
  );

  const setVal = (k: string, v: string) => setValues((s) => ({ ...s, [k]: v }));

  const onSave = async () => {
    if (!dirtyKeys.length || saving) return;
    setSaving(true); setError(""); setNotice("");
    try {
      const updates: Record<string, string> = {};
      for (const k of dirtyKeys) updates[k] = values[k];
      const res = await updateEnvSettings(updates);
      setNotice(t.advancedSaved(res.applied.length));
      setRestartPending(!!res.restart_pending);
      applyData(await getEnvSettings());  // 刷新 is_set（密钥状态）并重置脏标记
    } catch (err) {
      setError(`${t.advancedSaveFail}: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setSaving(false);
    }
  };

  const saveBtn = (
    <button
      onClick={onSave}
      disabled={!dirtyKeys.length || saving}
      className="brand-grad flex items-center gap-1.5 rounded-xl px-3.5 py-1.5 text-xs font-medium text-white shadow-card transition hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-40"
    >
      <Icon name="check" size={13} />
      {saving ? t.advancedSaving : t.advancedSave}
      {dirtyKeys.length > 0 && !saving && (
        <span className="rounded-full bg-white/20 px-1.5 text-[10px]">{dirtyKeys.length}</span>
      )}
    </button>
  );

  return (
    <main className="scroll-slim min-h-full flex-1 overflow-y-auto bg-canvas px-6 py-6 text-fg">
      <div className="mx-auto max-w-5xl">
        <PageHeader
          icon="settings"
          title={t.advancedSettings}
          subtitle={t.advancedSub}
          backLabel={t.consoleBack}
          actions={!forbidden && data ? saveBtn : undefined}
        />

        {/* 顶部常驻小提示：保存过 .env 但后端还没重启时一直显示（重启进程后自动消失） */}
        {restartPending && !forbidden && (
          <div className="sticky top-0 z-10 mb-3 flex flex-wrap items-center gap-2 rounded-xl border border-warn/30 bg-canvas/90 px-3.5 py-2.5 text-xs text-warn shadow-card backdrop-blur">
            <Icon name="refresh" size={14} className="shrink-0" />
            <span className="flex-1">{t.advancedRestartBanner}</span>
            <code className="rounded-md border border-warn/30 bg-warn/10 px-2 py-0.5 font-mono text-[11px] text-warn">
              bash deploy/stop.sh && bash deploy/start.sh
            </code>
          </div>
        )}

        {forbidden && (
          <div className="flex items-center gap-2 rounded-xl border border-warn/30 bg-warn/10 px-3.5 py-3 text-sm text-warn">
            <Icon name="shield" size={16} /> {t.advancedForbidden}
          </div>
        )}

        {!forbidden && error && (
          <p className="mb-3 flex items-center gap-1.5 rounded-xl border border-danger/30 bg-danger/10 px-3.5 py-2.5 text-xs text-danger">
            <Icon name="alert" size={14} /> {error}
          </p>
        )}

        {notice && (
          <p className="mb-3 flex items-center gap-1.5 rounded-xl border border-ok/30 bg-ok/10 px-3.5 py-2.5 text-xs text-ok">
            <Icon name="check" size={14} /> {notice}
          </p>
        )}

        {loading && <p className="text-sm text-dim">…</p>}

        {!forbidden && data && (
          <div className="space-y-4 pb-6">
            {data.groups.map((g) => {
              const items = data.items.filter((it) => it.group === g.id);
              if (!items.length) return null;
              return (
                <section key={g.id} className="rounded-2xl border border-line bg-panel p-4 shadow-card">
                  <h2 className="mb-3 flex items-center gap-1.5 text-sm font-semibold text-fg">
                    <Icon name="settings" size={14} className="text-accent" />
                    {groupTitle(g.id, t)}
                  </h2>
                  <div className="grid gap-3 sm:grid-cols-2">
                    {items.map((it) => (
                      <FieldRow
                        key={it.key}
                        item={it}
                        value={values[it.key] ?? ""}
                        onChange={(v) => setVal(it.key, v)}
                        t={t}
                      />
                    ))}
                  </div>
                </section>
              );
            })}
          </div>
        )}
      </div>
    </main>
  );
}
