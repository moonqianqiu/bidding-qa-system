"use client";

// 图片附件（v2.3 双通道，Phase 2 多图）：选图只建档（本地 File 不上传），发送时才
// 逐张双压缩 + POST /api/vision 换 image_ref——被丢弃的附件不再烧视觉调用。
// 失败语义与 v2.2 一致：chip 留错态，发送继续但不带该图。
// 每轮图片+文件合计上限由页面统一收口（CHAT_FILE_MAX_TOTAL，health 下发）。

import { useCallback, useRef, useState } from "react";
import type { Attachment } from "@/lib/types";
import { newId } from "@/lib/id";
import { compressImage } from "@/lib/image";
import { postVision } from "@/lib/api";

export type DocMode = "auto" | "ocr"; // 开关：关=Qwen 自动路由，开=强制按文档解析

const MAX_IMAGES = 3; // 兜底；真实上限是「图片 + 文件合计 3」

export function useImageAttachments() {
  const [attachments, setAttachments] = useState<Attachment[]>([]);
  const [preparing, setPreparing] = useState(false);
  // 防重入必须用 ref：同一次点击里连续两次调用时 state 还没刷新，付费视觉会被打两遍。
  const preparingRef = useRef(false);
  const attachmentsRef = useRef<Attachment[]>([]);
  const files = useRef(new Map<string, File>());

  const commit = useCallback((next: Attachment[]) => {
    attachmentsRef.current = next;
    setAttachments(next);
  }, []);

  const pickImages = useCallback((picked: File[]) => {
    const room = MAX_IMAGES - attachmentsRef.current.length;
    if (room <= 0 || !picked.length) return;
    const entries: Attachment[] = picked.slice(0, room).map((file) => {
      const id = newId();
      files.current.set(id, file);
      return { id, name: file.name };
    });
    commit([...attachmentsRef.current, ...entries]);
  }, [commit]);

  const remove = useCallback((id: string) => {
    files.current.delete(id);
    commit(attachmentsRef.current.filter((a) => a.id !== id));
  }, [commit]);

  // 发送前逐张解析：preview(1024/0.85) 给 Qwen 路由，original(2000/0.92) 供 OCR 通道。
  // 成功即消耗；失败保留错态 chip（发送继续，但不带该图）。
  const prepareForSend = useCallback(async (mode: DocMode): Promise<string[]> => {
    const items = attachmentsRef.current;
    if (!items.length || preparingRef.current) return [];
    preparingRef.current = true;
    setPreparing(true);
    const refs: string[] = [];
    const failed = new Set<string>();
    try {
      for (const item of items) {
        const file = files.current.get(item.id);
        if (!file) {
          failed.add(item.id);
          continue;
        }
        try {
          const preview = await compressImage(file);
          const original = await compressImage(file, 2000, 0.92);
          const r = await postVision(preview, file.name, { original, mode });
          refs.push(r.image_ref);
          files.current.delete(item.id);
        } catch {
          failed.add(item.id);
        }
      }
      commit(attachmentsRef.current
        .filter((a) => failed.has(a.id))
        .map((a) => ({ ...a, error: true })));
      return refs;
    } finally {
      preparingRef.current = false;
      setPreparing(false);
    }
  }, [commit]);

  return { attachments, preparing, pickImages, remove, prepareForSend };
}