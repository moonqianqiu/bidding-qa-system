#!/usr/bin/env bash
# 本机 Jaeger v2（OTLP 4317/4318 + UI 16686）；默认内存存储，重启即清。
# 用途：可观测性演示/排查。默认不随 deploy/start.sh 启动；需要时单独拉起。
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RUN="$ROOT/data/run"; mkdir -p "$RUN"
port_up(){ netstat -an | grep LISTENING | grep -qE "[:.]$1[[:space:]]"; }
if port_up 16686; then
  echo "Jaeger 已在运行 (:16686)"
  exit 0
fi
if [ ! -f "$ROOT/services/jaeger/jaeger.exe" ]; then
  echo "未找到 services/jaeger/jaeger.exe（请先把 Jaeger 发行包解压到 services/jaeger/）" >&2
  exit 1
fi
( cd "$ROOT/services/jaeger" && ./jaeger.exe > "$RUN/jaeger.log" 2>&1 & )
for _ in $(seq 1 30); do port_up 16686 && break; sleep 1; done
if port_up 16686; then
  echo "Jaeger 就绪 → UI http://127.0.0.1:16686 | OTLP http://127.0.0.1:4318 (日志 data/run/jaeger.log)"
else
  echo "Jaeger 未就绪，日志见 data/run/jaeger.log" >&2; exit 1
fi
