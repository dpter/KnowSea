#!/usr/bin/env bash
# 查看后端运行状态
# 用法：bash scripts/status.sh  —— 仅 Git Bash 可用
# 如果你在 WSL 里，请改用 PowerShell 脚本：.\scripts\status.ps1
set -uo pipefail

if grep -qi microsoft /proc/version 2>/dev/null; then
  echo "检测到 WSL 环境：请在 PowerShell 中改用 .\\scripts\\status.ps1"
  exit 1
fi

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PID_FILE="data/uvicorn.pid"
LOG_FILE="logs/uvicorn.log"
APP_LOG="logs/app.log"
PORT=8000

echo "=== 健康探针 ==="
if curl -fsS "http://127.0.0.1:${PORT}/health/live" 2>/dev/null; then
  echo ""
  echo "状态：运行中"
else
  echo "状态：未运行"
fi

echo ""
echo "=== PID 文件 ==="
if [ -f "$PID_FILE" ]; then
  PID="$(cat "$PID_FILE")"
  echo "记录 PID：$PID"
  if kill -0 "$PID" 2>/dev/null; then
    echo "进程存活：是"
  else
    echo "进程存活：否（可能是残留的过期 PID）"
  fi
else
  echo "无 PID 文件（不是用 start.sh 启动的，或已停止）"
fi

echo ""
echo "=== 结构化日志尾部（logs/app.log） ==="
if [ -f "$APP_LOG" ]; then
  tail -8 "$APP_LOG"
else
  echo "无结构化日志文件"
fi

echo ""
echo "=== uvicorn 日志尾部（logs/uvicorn.log） ==="
if [ -f "$LOG_FILE" ]; then
  tail -8 "$LOG_FILE"
else
  echo "无 uvicorn 日志文件"
fi

echo ""
echo "实时跟踪：bash scripts/logs.sh"
