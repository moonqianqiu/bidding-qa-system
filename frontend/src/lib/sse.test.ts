import { afterEach, describe, expect, it, vi } from "vitest";
import { makeSeqGuard, parseBlock, streamChat } from "@/lib/sse";
import type { SSEEvent } from "@/lib/types";

const encoder = new TextEncoder();

function streamOf(chunks: string[]): ReadableStream<Uint8Array> {
  return new ReadableStream({
    start(controller) {
      for (const c of chunks) controller.enqueue(encoder.encode(c));
      controller.close();
    },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("parseBlock", () => {
  it("解析 data 行并忽略注释/ping 空块", () => {
    expect(parseBlock('event: message\ndata: {"type":"token","text":"你好"}'))
      .toEqual({ type: "token", text: "你好" });
    expect(parseBlock(": keep-alive\n\ndata: {\"type\":\"ping\"}"))
      .toEqual({ type: "ping" });
    expect(parseBlock("event: message")).toBeNull();
  });

  it("坏 JSON 返回 null，不抛给流循环", () => {
    expect(parseBlock("data: {oops")).toBeNull();
  });
});

describe("makeSeqGuard", () => {
  it("按 seq 丢弃重复与倒序，ping 永远放行", () => {
    const guard = makeSeqGuard();
    const ev = (seq?: number, type = "token") =>
      ({ type, seq } as SSEEvent);
    expect(guard(ev(1))).toBe(true);
    expect(guard(ev(1))).toBe(false);
    expect(guard(ev(2))).toBe(true);
    expect(guard(ev(1))).toBe(false);
    expect(guard({ type: "ping" } as SSEEvent)).toBe(true);
  });
});

describe("streamChat", () => {
  it("跨 chunk 切分的两个事件都能按序送达", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(
      streamOf([
        'data: {"type":"token","seq":1,"text":"你',
        '好"}\n\ndata: {"type":"done","seq":2}\n\n',
      ]),
      { status: 200 },
    )));
    const events: SSEEvent[] = [];
    await streamChat(
      { conversation_id: null, message: "q", web_enabled: false, client_msg_id: "c1" },
      { onEvent: (e) => events.push(e), onError: (e) => { throw e; } },
    );
    expect(events.map((e) => e.type)).toEqual(["token", "done"]);
    expect(events[0].text).toBe("你好");
  });

  it("HTTP 错误带 error_code/message 走 onError", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(
      JSON.stringify({ error_code: 4041, message: "会话不存在" }),
      { status: 404, headers: { "Content-Type": "application/json" } },
    )));
    const onError = vi.fn();
    await streamChat(
      { conversation_id: "c", message: "q", web_enabled: false, client_msg_id: "c2" },
      { onEvent: vi.fn(), onError },
    );
    expect(onError).toHaveBeenCalledTimes(1);
    expect(onError.mock.calls[0][0].message).toBe("[4041] 会话不存在");
  });

  it("主动中断（AbortError）静默返回，不报错", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(
      new DOMException("aborted", "AbortError")));
    const onError = vi.fn();
    await streamChat(
      { conversation_id: null, message: "q", web_enabled: false, client_msg_id: "c3" },
      { onEvent: vi.fn(), onError },
    );
    expect(onError).not.toHaveBeenCalled();
  });
});
