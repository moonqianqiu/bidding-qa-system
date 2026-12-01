#!/usr/bin/env bash
# 本地 bge-m3 ONNX 嵌入服务启动（Windows / Git Bash；CPU int8）
# 对齐远端 deploy/emb/emb-start.sh：pid 文件 + nohup 日志 + 进程存活检查。
set -uo pipefail

BASE="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PY="$BASE/deploy/emb/.venv/Scripts/python.exe"
MODEL="$BASE/data/models/bge-m3-onnx/model_int8.onnx"
TOK="$BASE/data/models/bge-m3/tokenizer.json"
KEY="${EMB_API_KEY_FILE:-$BASE/data/run/emb-api-key.txt}"
LOG="$BASE/data/run/emb.log"
PID="$BASE/data/run/emb.pid"
HOST="${EMB_HOST:-127.0.0.1}"
PORT="${EMB_PORT:-8003}"

mkdir -p "$BASE/data/run"
[[ -x "$PY" ]] || { echo "Missing venv python: $PY（先跑 uv venv --python 3.12 deploy/emb/.venv）" >&2; exit 1; }
[[ -s "$KEY" ]] || { echo "Missing api key file: $KEY" >&2; exit 1; }
[[ -f "$MODEL" ]] || { echo "Missing ONNX model: $MODEL" >&2; exit 1; }
[[ -f "$TOK" ]] || { echo "Missing tokenizer: $TOK" >&2; exit 1; }
if [[ -f "$PID" ]] && kill -0 "$(<"$PID")" 2>/dev/null; then
  echo "emb service already running (PID $(<"$PID"))"
  exit 1
fi

cd "$BASE/deploy/emb"
export EMB_MODEL_DIR="$BASE/data/models/bge-m3-onnx"
export EMB_ONNX_MODEL="$MODEL"
export EMB_TOKENIZER="$TOK"
export EMB_API_KEY_FILE="$KEY"
export EMB_PORT="$PORT" EMB_HOST="$HOST"
export EMB_MAX_LENGTH="${EMB_MAX_LENGTH:-2048}"
export EMB_THREADS="${EMB_THREADS:-6}"
nohup "$PY" -m uvicorn onnx_server:app \
  --host "$HOST" --port "$PORT" --workers 1 --log-level info \
  </dev/null >>"$LOG" 2>&1 &
echo $! > "$PID"
# 等端口就绪后把 pid 文件改成**真实监听者**（Windows pid）——与其它服务 pid 口径一致，
# status.sh 才不会把它显示成「旧式」；模型加载 + 预热量级 5~45s。
winpid=""
for _ in $(seq 1 120); do
  winpid=$(netstat -ano | grep LISTENING | grep -E "[:.]$PORT[[:space:]]" | awk '{print $NF; exit}')
  [ -n "$winpid" ] && break
  sleep 1
done
if [ -n "$winpid" ]; then
  echo "$winpid" > "$PID"
  echo "Started bge-m3 ONNX on $HOST:$PORT (winpid $winpid); log: $LOG"
else
  echo "Started bge-m3 ONNX on $HOST:$PORT (still loading; pid file holds launcher $(<"$PID")); log: $LOG"
fi
