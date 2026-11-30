"use client";

// 指标说明小圆点 ⓘ：悬停或键盘聚焦显示说明气泡（纯 CSS，无 JS）。
// 说明文案由调用方传入（已本地化），组件本身不含文案。

export default function InfoDot({ text }: { text: string }) {
  return (
    <span className="group/info relative inline-flex align-middle">
      <span
        tabIndex={0}
        role="img"
        aria-label={text}
        className="flex h-3.5 w-3.5 cursor-help items-center justify-center rounded-full border border-line text-[9px] font-semibold leading-none text-faint transition group-hover/info:border-accent group-hover/info:text-accent group-focus-within/info:border-accent group-focus-within/info:text-accent"
      >
        i
      </span>
      <span className="pointer-events-none absolute bottom-full left-1/2 z-50 mb-1.5 hidden w-56 -translate-x-1/2 rounded-lg border border-line bg-panel px-2.5 py-2 text-[11px] font-normal leading-relaxed text-dim shadow-pop group-hover/info:block group-focus-within/info:block">
        {text}
      </span>
    </span>
  );
}
