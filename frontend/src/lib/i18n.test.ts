import { describe, expect, it } from "vitest";
import { tOf } from "@/lib/i18n";

describe("i18n", () => {
  it("zh/en 键集合完全一致且无空文案", () => {
    const zh = tOf("zh");
    const en = tOf("en");
    expect(Object.keys(en).sort()).toEqual(Object.keys(zh).sort());
    for (const key of Object.keys(zh) as Array<keyof typeof zh>) {
      expect(String(zh[key]).trim()).not.toBe("");
      expect(String(en[key]).trim()).not.toBe("");
    }
  });
});
