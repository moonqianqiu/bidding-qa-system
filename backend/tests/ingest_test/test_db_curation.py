"""F6 数据质量修正（curated overrides）：已核实的源数据错误 → 金额记不可用。"""

from __future__ import annotations

from openpyxl import Workbook

from bidqa.ingest.db_import import read_rows


def test_curated_outlier_amount_is_corrected(tmp_path) -> None:
    """BZGY2023CG141 源表 66 亿明显错误 → 按用户拍板的量级修正写 660,000，
    并进 warning 清单（标明是估算修正，不是源表原值）；未登记行保持归一后的原值。"""
    wb = Workbook()
    ws = wb.active
    ws.append(["项目编号", "项目名称", "中标金额"])
    ws.append(["BZGY2023CG141", "涡阳县残疾人阳光家园计划托养服务", 6_600_000_000])
    ws.append(["IT-OK-1", "正常项目", "66万"])
    path = tmp_path / "sample.xlsx"
    wb.save(path)

    rows, warnings = read_rows(path)
    by_no = {r["project_no"]: r for r in rows}
    assert by_no["BZGY2023CG141"]["award_amount"] == 660_000  # 量级修正（估算值）
    assert by_no["IT-OK-1"]["award_amount"] == 660_000  # 未登记行不受影响
    assert any("数据质量修正 BZGY2023CG141" in w and "估算值" in w for w in warnings)
