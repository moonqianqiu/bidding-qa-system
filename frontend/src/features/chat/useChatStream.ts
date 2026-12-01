"use client";

// 问答流 hook（A8 中断保留 / A4 seq 守卫 / WP3 rAF 合帧）：send/stop 与流式渲染机器。
// 从 page.tsx 抽出（C7）：会话状态经依赖注入（patchLastAssistant/refreshList 等），
// 本 hook 只管「一次提问的生命周期」——请求序号防旧流覆盖、token 入缓冲
// 合帧 flush（~30fps）、done/error/中断收尾。

import { useCallback, useEffect, useRef, useState } from "react";
import type { ChatMessage } from "@/lib/types";
import { makeSeqGuard, streamChat } from "@/lib/sse";
import type { AuthUser } from "@/lib/auth";
import { newId } from "@/lib/id";
import type { useChatSessions } from "@/features/chat/useChatSessions";

type Sessions = ReturnType<typeof useChatSessions>;

export function useChatStream(
  authUser: AuthUser | null,
  sessions: Sessions,
  webEnabled: boolean,
  provider: string,
  lang: "zh" | "en",
) {
  const { active, updateConvo, patchLastAssistant, resetLastAssistant, refreshList } = sessions;
  const [streaming, setStreaming] = useState(false);
  // 图片附件状态在 useImageAttachment（v2.3 双通道）：本 hook 只消费解析产出的 image_refs

  const abortRef = useRef<AbortController | null>(null);
  const requestSeqRef = useRef(0); // A8 请求序号：旧流事件不得覆盖新会话
  const inFlightRef = useRef(false); // P0-6 同步闸门：streaming 是异步 state，图片解析窗口内闭包仍读到 false
  // WP3 打字机平滑：token 先入缓冲，rAF 合帧 flush（~30fps）。
  // 量测依据（2026-11-08）：后端 token 到达 p50=75ms 相对平滑，卡顿主因是每 token
  // 全量渲染；用户体系后会话改服务端主，localStorage 落盘逻辑整体移除。
  const pendingRef = useRef({ content: "" });
  const rafRef = useRef<number | null>(null);
  const lastFlushRef = useRef(0);

  // 合帧 flush：把缓冲增量打进最后一条助手消息（~30fps 渲染合帧，非持久化）
  const flushPending = useCallback(
    (convoId: string) => {
      const { content } = pendingRef.current;
      if (!content) return;
      pendingRef.current = { content: "" };
      patchLastAssistant(convoId, (m) => ({
        ...m,
        content: m.content + content,
        statusStage: undefined,
      }));
    },
    [patchLastAssistant],
  );

  const startFlusher = useCallback(
    (convoId: string) => {
      if (rafRef.current != null) return;
      lastFlushRef.current = 0;
      const tick = (t: number) => {
        if (t - lastFlushRef.current >= 33) { // ~30fps 合帧：后端 p50 75ms，同帧多 token 合并渲染
          lastFlushRef.current = t;
          flushPending(convoId);
        }
        rafRef.current = requestAnimationFrame(tick);
      };
      rafRef.current = requestAnimationFrame(tick);
    },
    [flushPending],
  );

  const stopFlusher = useCallback(() => {
    if (rafRef.current != null) {
      cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
  }, []);

  // P1-24（审计）：卸载 cleanup——rAF 合帧循环只有流结束才停，401 跳登录/切路由时
  // fetch 与 rAF 都泄漏、卸载后仍 setState。abort 中断保留语义（A8）已流正文不动。
  useEffect(() => () => {
    stopFlusher();
    abortRef.current?.abort();
  }, [stopFlusher]);

  // 流式主循环（send / regenerate 共用）：请求序号、rAF 合帧、事件落位与收尾。
  // 事件永远写「最后一条助手消息」——两个入口都保证目标就是最后一条。
  const runStream = useCallback(
    async (opts: {
      convoId: string;
      text: string;
      clientMsgId: string;
      imageRefs?: string[];
      fileRefs?: string[];
      regenerate?: boolean;
    }) => {
      const { convoId, text, clientMsgId, imageRefs, fileRefs, regenerate } = opts;
      const requestSeq = ++requestSeqRef.current;
      setStreaming(true);
      const guard = makeSeqGuard();
      const controller = new AbortController();
      abortRef.current?.abort(); // P0-6：新流先断旧流（旧 fetch 不 abort 会在服务端跑完整轮）
      abortRef.current = controller;
      pendingRef.current = { content: "" }; // WP3：新流清缓冲
      startFlusher(convoId);

      await streamChat(
        {
          conversation_id: convoId,
          message: text,
          web_enabled: webEnabled,
          image_refs: imageRefs,
          file_refs: fileRefs,
          provider: provider || null,
          client_msg_id: clientMsgId,
          lang: lang === "en" ? "en" : "zh", // P1：界面语言 → 回答语言
          regenerate: regenerate || undefined, // A7：就地重跑最后一条回答
        },
        {
          onEvent: (event) => {
            if (requestSeqRef.current !== requestSeq) return; // 旧流，丢弃（A8）
            if (!guard(event)) return; // 乱序/重复，丢弃（A4）
            switch (event.type) {
              case "status":
                patchLastAssistant(convoId, (m) => ({ ...m, statusStage: event.stage ?? "" }));
                break;
              case "tool_call": { // B 实时步骤：模型决定调用哪些工具
                const round = event.round ?? 0;
                const calls = event.calls ?? [];
                patchLastAssistant(convoId, (m) => {
                  const steps = [...(m.steps ?? [])];
                  const i = steps.findIndex((s) => s.round === round);
                  if (i >= 0) steps[i] = { ...steps[i], calls };
                  else steps.push({ round, calls });
                  return { ...m, steps };
                });
                break;
              }
              case "tool_result": { // B 实时步骤：工具执行结果摘要（计数，无正文）
                const round = event.round ?? 0;
                const results = event.results ?? [];
                patchLastAssistant(convoId, (m) => {
                  const steps = [...(m.steps ?? [])];
                  const i = steps.findIndex((s) => s.round === round);
                  if (i >= 0) steps[i] = { ...steps[i], results };
                  else steps.push({ round, calls: [], results });
                  return { ...m, steps };
                });
                break;
              }
              case "token":
                pendingRef.current.content += (event.text ?? ""); // 缓冲，rAF 合帧渲染
                break;
              case "reset": // A9：清空已流正文与队列，等待 status 重新进入 token
                pendingRef.current = { content: "" };
                patchLastAssistant(convoId, (m) => ({ ...m, content: "" }));
                break;
              case "done":
                flushPending(convoId); // 同步 flush 残余
                patchLastAssistant(convoId, (m) => ({
                  ...m,
                  done: event,
                  sources: event.clarify ? [] : event.sources,
                  charts: event.charts,
                  statusStage: undefined,
                }));
                refreshList(); // 服务端已在 done 前落库：取回服务端标题/排序
                break;
              case "error":
                flushPending(convoId);
                patchLastAssistant(convoId, (m) => ({
                  ...m, error: `[${event.error_code}] ${event.message ?? "未知错误"}`,
                  statusStage: undefined,
                }));
                break;
              default: // ping 忽略（A4）
                break;
            }
          },
          onError: (err: Error) => {
            if (requestSeqRef.current !== requestSeq) return;
            flushPending(convoId); // 中断/断连：残余正文保留在内存
            patchLastAssistant(convoId, (m) => ({ ...m, error: err.message }));
          },
        },
        controller.signal,
      ).finally(() => {
        stopFlusher();
        if (requestSeqRef.current === requestSeq) {
          flushPending(convoId); // 收尾残余 flush（done/error 路径通常已 flush 空）
          setStreaming(false);
          abortRef.current = null;
          inFlightRef.current = false; // P0-6：与本流配对释放
          // 流结束仍未 done/error（中断/断连）→ 标记保留（A8）
          patchLastAssistant(convoId, (m) =>
            m.done || m.error ? m : { ...m, interrupted: true, statusStage: undefined });
        }
      });
    },
    [webEnabled, provider, lang, patchLastAssistant, flushPending, startFlusher, stopFlusher, refreshList],
  );

  const send = useCallback(
    async (text: string, imageRefs?: string[], fileRefs?: string[]) => {
      if (!active || streaming || inFlightRef.current) return; // P0-6：同步闸门补 state 时窗
      inFlightRef.current = true;
      const convoId = active.id;
      const userMsg: ChatMessage = {
        id: newId(), role: "user", content: text, ts: Date.now(),
      };
      const assistantMsg: ChatMessage = {
        id: newId(), role: "assistant", content: "", ts: Date.now(),
      };
      updateConvo(convoId, (c) => ({
        ...c,
        title: c.messages.length === 0 ? text.slice(0, 20) : c.title,
        messages: [...c.messages, userMsg, assistantMsg],
        updatedAt: Date.now(),
      }));
      await runStream({ convoId, text, clientMsgId: userMsg.id, imageRefs, fileRefs });
    },
    [active, streaming, updateConvo, runStream],
  );

  // A7 重新生成：就地重跑最后一条回答（不新增问答对；后端 regenerate 替换落库 assistant）。
  const regenerate = useCallback(async () => {
    if (!active || streaming || inFlightRef.current) return;
    const msgs = active.messages;
    const last = msgs[msgs.length - 1];
    if (!last || last.role !== "assistant") return;
    let question = "";
    for (let i = msgs.length - 2; i >= 0; i -= 1) {
      if (msgs[i].role === "user") { question = msgs[i].content; break; }
    }
    if (!question) return;
    inFlightRef.current = true;
    const convoId = active.id;
    // 清掉旧答案的全部结构化产物，保留消息 id 以稳定 React key；
    // 必须用 resetLastAssistant（强重置，已完成消息也要清）——清掉 done 后
    // 它重新变成「未完成」，后续流式补丁才能继续写入。
    resetLastAssistant(convoId, (m) => ({
      ...m,
      content: "",
      statusStage: undefined,
      steps: undefined,
      sources: undefined,
      charts: undefined,
      done: undefined,
      error: undefined,
      interrupted: undefined,
      feedback: null,
      ts: Date.now(),
    }));
    await runStream({ convoId, text: question, clientMsgId: newId(), regenerate: true });
  }, [active, streaming, resetLastAssistant, runStream]);

  const stop = useCallback(() => {
    abortRef.current?.abort(); // 中断保留已流内容（A8）
  }, []);

  return { streaming, send, stop, regenerate };
}
