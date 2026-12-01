"use client";

// F2 聊天附件（PDF/TXT/MD，≤3 个）：选文件即解析成 file_ref（用完即走）。
// 页数超限 → needs_range（chip 内给页范围后重解析）；扫描件/类型/体积错误 → error chip，
// 发送继续但不带该文件（与图片附件一致的「尽力而为」语义）。

import { useCallback, useRef, useState } from "react";
import { ApiError, postFileParse } from "@/lib/api";
import { fileToBase64 } from "@/lib/file";
import { newId } from "@/lib/id";
import type { FileAttachment } from "@/lib/types";

const MAX_FILES = 3;
const SUPPORTED = /\.(pdf|txt|md)$/i;

type ParseDetail = { reason?: string; pages_total?: number; max_pages?: number };

type FileLimits = { max_total?: number; max_mb?: number };

export function useFileAttachments(limits?: FileLimits) {
  const maxFiles = limits?.max_total ?? MAX_FILES;
  const maxBytes = Math.max(1, limits?.max_mb ?? 5) * 1024 * 1024;
  const [files, setFiles] = useState<FileAttachment[]>([]);
  const filesRef = useRef<FileAttachment[]>([]);
  const blobs = useRef(new Map<string, File>());

  const commit = useCallback((next: FileAttachment[]) => {
    filesRef.current = next;
    setFiles(next);
  }, []);

  const patch = useCallback((id: string, upd: Partial<FileAttachment>) => {
    commit(filesRef.current.map((f) => (f.id === id ? { ...f, ...upd } : f)));
  }, [commit]);

  const parseOne = useCallback(async (id: string, file: File, pageRange: string) => {
    patch(id, { status: "parsing", pageRange, error: undefined, reason: undefined });
    try {
      const b64 = await fileToBase64(file);
      const r = await postFileParse(b64, file.name, pageRange || undefined);
      patch(id, {
        status: "ready", ref: r.file_ref, pagesUsed: r.pages_used,
        pagesTotal: r.pages_total, truncated: r.truncated,
        ocrPages: r.ocr_pages, ocrSkipped: r.ocr_skipped_pages,
      });
    } catch (err) {
      const detail = err instanceof ApiError ? (err.detail as ParseDetail | undefined) : undefined;
      const message = err instanceof Error ? err.message : undefined;
      if (detail?.reason === "too_many_pages") {
        patch(id, {
          status: "needs_range", reason: "too_many_pages",
          pagesTotal: detail.pages_total, error: message,
        });
      } else {
        patch(id, {
          status: "error", reason: detail?.reason ?? "parse_error", error: message,
        });
      }
    }
  }, [patch]);

  const addFiles = useCallback((picked: File[]) => {
    if (!picked.length) return;
    const room = maxFiles - filesRef.current.length;
    if (room <= 0) return;
    const entries: FileAttachment[] = picked.slice(0, room).map((file) => {
      const id = newId();
      const base: FileAttachment = { id, name: file.name, status: "parsing", pageRange: "" };
      if (!SUPPORTED.test(file.name)) {
        return { ...base, status: "error", reason: "unsupported_type" };
      }
      if (file.size > maxBytes) {
        return { ...base, status: "error", reason: "too_large" };
      }
      blobs.current.set(id, file);
      return base;
    });
    commit([...filesRef.current, ...entries]);
    for (const entry of entries) {
      if (entry.status !== "parsing") continue;
      const file = blobs.current.get(entry.id);
      if (file) void parseOne(entry.id, file, "");
    }
  }, [commit, maxBytes, maxFiles, parseOne]);

  const remove = useCallback((id: string) => {
    blobs.current.delete(id);
    commit(filesRef.current.filter((f) => f.id !== id));
  }, [commit]);

  const setRangeText = useCallback((id: string, pageRange: string) => {
    patch(id, { pageRange });
  }, [patch]);

  const setRange = useCallback((id: string, pageRange: string) => {
    const file = blobs.current.get(id);
    if (!file) return;
    void parseOne(id, file, pageRange.trim());
  }, [parseOne]);

  const prepareForSend = useCallback((): string[] => {
    const ready = filesRef.current.filter((f) => f.status === "ready" && f.ref);
    const refs = ready.map((f) => f.ref as string);
    if (ready.length) { // 成功即消耗（file_ref TTL 10min，不跨轮复用）
      for (const f of ready) blobs.current.delete(f.id);
      commit(filesRef.current.filter((f) => f.status !== "ready"));
    }
    return refs;
  }, [commit]);

  return {
    files,
    preparing: files.some((f) => f.status === "parsing"),
    addFiles, remove, setRange, setRangeText, prepareForSend,
  };
}