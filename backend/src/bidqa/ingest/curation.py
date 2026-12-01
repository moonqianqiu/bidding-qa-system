"""F6 业务库导入的数据质量修正（curated overrides）。

只登记**已核实为源数据错误**的记录，修正是显式、可追溯的：
- 字段置 None = 「不可用」（AGENTS 红线：取不到绝不等同于 0）
- 字段给具体值 = **用户拍板的量级修正**；reason 必须写明依据，并标明不是源表原值
- 不改写甲方原始文件；重新导入时由 `db_import.read_rows` 统一应用并进 warning 清单

登记依据（BZGY2023CG141）：
- 甲方源表 `招标采购标的物信息提取训练数据.xlsx` 第 3153 行中标金额为 6,600,000,000
- 同类「阳光家园计划」托养服务为几十万元级；同名项目 2024 年版
  （BZGY2024CG160）公开成交 628,000 元 → 该值量级差约 4 个数量级，判为源数据抽取错误
- 2026-12-01 用户拍板：按量级修正为 **660,000（66 万）**——这是估算修正，
  不是公开渠道核实的精确值；保留 warning 留痕，禁止当作源表原值引用
"""

from __future__ import annotations

from typing import Any

CURATED_OVERRIDES: dict[str, dict[str, Any]] = {
    "BZGY2023CG141": {
        "award_amount": 660_000,
        "reason": (
            "源表中标金额 6,600,000,000（66 亿）与同类托养服务量级不符"
            "（2024 年同项目公开成交 628,000 元，差约 4 个数量级），"
            "判为源数据抽取错误；经用户拍板按量级修正为 660,000 元（估算值，非源表原值）"
        ),
    },
}


def apply_curation(row: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """按项目编号应用已核实的修正；返回 (row, 警告消息或 None)。"""
    project_no = str(row.get("project_no") or "")
    fix = CURATED_OVERRIDES.get(project_no)
    if not fix:
        return row, None
    for field, value in fix.items():
        if field == "reason":
            continue
        row[field] = value
    return row, f"数据质量修正 {project_no}: {fix.get('reason', '')}"
