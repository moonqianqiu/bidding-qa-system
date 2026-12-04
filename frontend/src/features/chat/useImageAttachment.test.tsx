import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useImageAttachments } from "@/features/chat/useImageAttachment";
import { compressImage } from "@/lib/image";
import { postVision } from "@/lib/api";

vi.mock("@/lib/image", () => ({
  compressImage: vi.fn(async () => "data:image/jpeg;base64,preview"),
}));
vi.mock("@/lib/api", () => ({
  postVision: vi.fn(async () => ({ image_ref: "ref-1" })),
}));

const file = (name: string) => new File(["x"], name, { type: "image/png" });

describe("useImageAttachments", () => {
  beforeEach(() => {
    vi.mocked(compressImage).mockClear();
    vi.mocked(postVision).mockClear();
  });

  it("选图最多 3 张（超出的不建档）", () => {
    const { result } = renderHook(() => useImageAttachments());
    act(() => {
      result.current.pickImages([file("a.png"), file("b.png"), file("c.png"), file("d.png")]);
    });
    expect(result.current.attachments.map((a) => a.name)).toEqual(["a.png", "b.png", "c.png"]);
  });

  it("单张失败保留错误 chip，成功的仍返回 ref", async () => {
    vi.mocked(postVision)
      .mockRejectedValueOnce(new Error("vision down"))
      .mockResolvedValueOnce({ image_ref: "ref-ok" } as never);
    const { result } = renderHook(() => useImageAttachments());
    act(() => {
      result.current.pickImages([file("bad.png"), file("ok.png")]);
    });
    let refs: string[] = [];
    await act(async () => {
      refs = await result.current.prepareForSend("auto");
    });
    expect(refs).toEqual(["ref-ok"]);
    expect(result.current.attachments).toHaveLength(1);
    expect(result.current.attachments[0]).toMatchObject({ name: "bad.png", error: true });
  });

  it("同一 tick 连续调用只跑一次付费视觉（useRef 门闩）", async () => {
    let release!: () => void;
    vi.mocked(postVision).mockImplementationOnce(() => new Promise((resolve) => {
      release = () => resolve({ image_ref: "ref-once" } as never);
    }));
    const { result } = renderHook(() => useImageAttachments());
    act(() => {
      result.current.pickImages([file("a.png")]);
    });
    let first!: Promise<string[]>;
    let second!: Promise<string[]>;
    act(() => {
      first = result.current.prepareForSend("auto");
      second = result.current.prepareForSend("auto"); // state 尚未刷新，必须被 ref 拦住
    });
    await waitFor(() => expect(postVision).toHaveBeenCalledTimes(1));
    await act(async () => {
      release();
      expect(await first).toEqual(["ref-once"]);
      expect(await second).toEqual([]);
    });
  });
});
