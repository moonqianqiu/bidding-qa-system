#!/usr/bin/env bash
# 本地 bge-m3 ONNX 嵌入服务停止（Windows / Git Bash）
# pid 文件优先记录真实监听者（Windows pid）；兼容旧式 launcher pid。
set -uo pipefail
BASE="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PID="$BASE/data/run/emb.pid"
if [[ ! -f "$PID" ]]; then
  echo "not running (no pid file)"
  exit 0
fi
pid="$(tr -dc '0-9' < "$PID")"
alive_wp() { ps -W 2>/dev/null | awk -v p="$1" '$4==p{print $4; exit}'; }
if [ -n "${pid:-}" ] && [ -n "$(alive_wp "$pid")" ]; then
  # 本环境 taskkill 常被拦（「用户名或密码不正确」），PowerShell 定向强停可用
  powershell -NoProfile -Command "Stop-Process -Id $pid -Force" 2>/dev/null || true
  sleep 1
  if [ -n "$(alive_wp "$pid")" ]; then
    taskkill //PID "$pid" //T //F >/dev/null 2>&1 || true
  fi
  if [ -n "$(alive_wp "$pid")" ]; then
    echo "stop failed (winpid $pid still alive)" >&2
    exit 1
  fi
  echo "stopped (winpid $pid)"
else
  echo "stale pid file (pid ${pid:-?})"
fi
rm -f "$PID"
