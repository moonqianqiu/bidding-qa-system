import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useChatStream } from "@/features/chat/useChatStream";
import type { useChatSessions } from "@/features/chat/useChatSessions";
import type { ChatMessage, SSEEvent } from "@/lib/types";
import { streamChat } from "@/lib/sse";

vi.mock("@/lib/sse", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/sse")>();
  return { ...actual, streamChat: vi.fn() };
});

type Sessions = ReturnType<typeof useChatSessions>;

function makeSessions() {
  let convo = {
    id: "c1",
    title: "",
    updatedAt: 0,
    messages: [] as ChatMessage[],
  };
  const refreshList = vi.fn();
  const sessions = {
    active: convo,
    updateConvo: (_id: string, updater: (c: typeof convo) => typeof convo) => {
      convo = updater(convo);
      sessions.active = convo;
    },
    patchLastAssistant: (_id: string, updater: (m: ChatMessage) => ChatMessage) => {
      const messages = [...convo.messages];
      messages[messages.length - 1] = updater(messages[messages.length - 1]);
      convo = { ...convo, messages };
      sessions.active = convo;
    },
    resetLastAssistant: (_id: string, updater: (m: ChatMessage) => ChatMessage) => {
      const messages = [...convo.messages];
      messages[messages.length - 1] = updater(messages[messages.length - 1]);
      convo = { ...convo, messages };
      sessions.active = convo;
    },
    refreshList,
  };
  return { sessions: sessions as unknown as Sessions, refreshList, getConvo: () => convo };
}

const ev = (seq: number, type: SSEEvent["type"], extra: Partial<SSEEvent> = {}) =>
  ({ seq, type, ...extra }) as SSEEvent;

describe("useChatStream", () => {
  beforeEach(() => {
    vi.mocked(streamChat).mockReset();
  });

  it("token 收尾 flush 进最后一条回答，done 触发列表刷新", async () => {
    vi.mocked(streamChat).mockImplementation(async (_payload, handlers) => {
      handlers.onEvent(ev(1, "token", { text: "答" }));
      handlers.onEvent(ev(2, "done", { sources: [], charts: [] }));
    });
    const { sessions, refreshList, getConvo } = makeSessions();
    const { result } = renderHook(() =>
      useChatStream(null, sessions, false, "", "zh"));
    await act(async () => {
      await result.current.send("问");
    });
    const convo = getConvo();
    expect(convo.messages).toHaveLength(2);
    expect(convo.messages[1].content).toBe("答");
    expect(convo.messages[1].done?.type).toBe("done");
    expect(refreshList).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(result.current.streaming).toBe(false));
  });

  it("seq 倒序事件被丢弃（只认更大 seq）", async () => {
    vi.mocked(streamChat).mockImplementation(async (_payload, handlers) => {
      handlers.onEvent(ev(2, "tool_call", {
        round: 1, calls: [{ name: "search_bp", arguments: {} }],
      }));
      handlers.onEvent(ev(1, "tool_call", {
        round: 1, calls: [{ name: "旧工具", arguments: {} }],
      }));
    });
    const { sessions, getConvo } = makeSessions();
    const { result } = renderHook(() =>
      useChatStream(null, sessions, false, "", "zh"));
    await act(async () => {
      await result.current.send("问");
    });
    expect(getConvo().messages[1].steps?.[0].calls?.[0].name).toBe("search_bp");
  });

  it("stop() 中断当前请求信号（已流正文保留）", async () => {
    let seen: AbortSignal | undefined;
    vi.mocked(streamChat).mockImplementation((_payload, _handlers, signal) => {
      seen = signal;
      return new Promise<void>((resolve) => {
        signal?.addEventListener("abort", () => resolve());
      });
    });
    const { sessions } = makeSessions();
    const { result } = renderHook(() =>
      useChatStream(null, sessions, false, "", "zh"));
    let sending: Promise<void>;
    act(() => {
      sending = result.current.send("问");
    });
    await waitFor(() => expect(seen).toBeDefined());
    act(() => result.current.stop());
    await act(async () => {
      await sending;
    });
    expect(seen?.aborted).toBe(true);
  });
});
