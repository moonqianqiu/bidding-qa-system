#!/usr/bin/env bash
# 本地 bge-m3 ONNX 嵌入服务：环境安装（Windows / Python 3.12；不装 torch）
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="$HERE/.venv"

uv venv --python 3.12 "$VENV"
uv pip install --python "$VENV/Scripts/python.exe" \
  onnxruntime onnx tokenizers numpy fastapi "uvicorn[standard]"
"$VENV/Scripts/python.exe" -c "
import onnxruntime, onnx, tokenizers, numpy
print('ort', onnxruntime.__version__, 'onnx', onnx.__version__,
      'tokenizers', tokenizers.__version__, 'numpy', numpy.__version__)
"
echo "INSTALL-WIN-DONE（模型文件见 deploy/emb/README.md）"
