"""把 bge-m3 ONNX（fp32，含 sparse/colbert 三输出）动态量化为 int8。

用法：
    python quantize_onnx.py <src.onnx> <dst.onnx> [--op-types MatMul]

说明：
- 动态量化只量化权重（MatMul），激活在运行时量化，CPU 上通常提速 2~4×；
- 源模型 >2GB 使用外置权重（.onnx_data），输出同样写成外置权重格式；
- 量化后用 `deploy/emb/onnx_ref_check.py` 与远端参考向量对比，确认 dense/sparse 未劣化。
"""

from __future__ import annotations

import sys

from onnxruntime.quantization import QuantType, quantize_dynamic


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    src, dst = sys.argv[1], sys.argv[2]
    op_types = None
    if "--op-types" in sys.argv:
        i = sys.argv.index("--op-types")
        op_types = [s.strip() for s in sys.argv[i + 1].split(",") if s.strip()]
    print(f"quantize {src} -> {dst} (op_types={op_types or 'default'})")
    quantize_dynamic(
        src,
        dst,
        op_types_to_quantize=op_types,
        weight_type=QuantType.QInt8,
        use_external_data_format=True,
    )
    print("DONE")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
