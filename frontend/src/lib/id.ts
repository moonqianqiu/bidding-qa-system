// 本地 id 生成单入口。
// `crypto.randomUUID()` 只在**安全上下文**（https / localhost）存在：用内网 IP + http
// 打开时它是 undefined，直接调用会抛 TypeError（参考库 🔴#6 同款坑）。
// 这里退回「时间戳 + 随机串」——该 id 只用于本地消息/会话列表的 key 与去重，
// 不进任何接口契约（服务端 id 由后端发），碰撞风险可忽略。

export function newId(): string {
  const c = globalThis.crypto as Crypto | undefined;
  if (typeof c?.randomUUID === "function") return c.randomUUID();
  return `local-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}
