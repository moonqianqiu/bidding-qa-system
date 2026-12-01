#!/usr/bin/env bash
# 停止本机 Jaeger（:16686 监听者）。
set -uo pipefail
PID=$(netstat -ano | grep LISTENING | grep -E "[:.]16686[[:space:]]" | awk '{print $NF}' | head -1)
if [ -z "${PID:-}" ]; then echo "Jaeger 未运行"; exit 0; fi
powershell -NoProfile -Command "Stop-Process -Id $PID -Force -ErrorAction SilentlyContinue" 2>/dev/null || true
echo "已停止 Jaeger (:16686, pid $PID)"
