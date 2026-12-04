// 后端基址唯一来源（P3）：SSE 与入库页此前各写一遍同一行，改端口/走代理容易漏一处。
// SSE 直连后端端口（docs/01 §1：生产经 /api/* 代理，SSE 直连——dev 代理
// 会把整个 SSE 缓冲到响应结束）。覆盖手段：构建时设 VITE_API_BASE=""（同源代理）
// 或指向其它后端地址。
export const API_BASE = (import.meta.env.VITE_API_BASE ?? "http://127.0.0.1:8000")
  .replace(/\/+$/, "");
