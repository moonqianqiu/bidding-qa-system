#!/usr/bin/env python3
"""pyrefly 计数门禁：按 JSON 报告卡 error/warning 上限（只减不增）。

为什么不用 `--baseline`：基线只记 {path, name}，同一文件里同名错误的新增会被
静默吞掉，且无法约束 warning。这里用真实计数：src 必须 0 error，warning 冻结
在当前存量；tests 先给存量预算，新增测试必须零 error（修掉存量后可下调预算）。

用法：
  python deploy/pyrefly_gate.py --label src --report src.json \
      --max-errors 0 --max-warnings 48
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--max-errors", required=True, type=int)
    parser.add_argument("--max-warnings", required=True, type=int)
    args = parser.parse_args()

    data = json.loads(args.report.read_text(encoding="utf-8"))
    entries = data.get("errors", [])
    errors = [e for e in entries if e.get("severity") == "error"]
    warnings = [e for e in entries if e.get("severity") == "warn"]

    ok = len(errors) <= args.max_errors and len(warnings) <= args.max_warnings
    print(f"[pyrefly:{args.label}] errors={len(errors)}/{args.max_errors} "
          f"warnings={len(warnings)}/{args.max_warnings}")
    if ok:
        return 0

    for e in errors[:20]:
        print(f"  ERROR {e.get('path')}:{int(e.get('line', 0)) + 1} "
              f"{e.get('name')} {e.get('description', '')[:160]}")
    if len(errors) > 20:
        print(f"  ... 其余 {len(errors) - 20} 条 error 见报告")
    if len(warnings) > args.max_warnings:
        print("  warning 超预算：请修掉新增项，或在下调存量后同步预算")
    return 1


if __name__ == "__main__":
    sys.exit(main())
