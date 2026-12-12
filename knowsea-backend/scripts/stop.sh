#!/usr/bin/env bash
# 停止知海 KnowSea 后端（杀掉 --reload 的整条进程链）
# 用法：bash scripts/stop.sh  —— 仅 Git Bash 可用
# 如果你在 WSL 里，请改用 PowerShell 脚本：.\scripts\stop.ps1
set -uo pipefail

if grep -qi microsoft /proc/version 2>/dev/null; then
  echo "检测到 WSL 环境：请在 PowerShell 中改用 .\\scripts\\stop.ps1"
  exit 1
fi

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PID_FILE="data/uvicorn.pid"
PORT=8000

# 收集要结束的 PID：PID 文件里的根进程 + 端口上监听的进程（兜底）
PIDS=""

if [ -f "$PID_FILE" ]; then
  ROOT_PID="$(cat "$PID_FILE")"
  PIDS="$PIDS $ROOT_PID"
fi

# 兼容 Windows netstat 与 Linux ss/lsof
if command -v netstat >/dev/null 2>&1; then
  PORT_PIDS="$(netstat -ano 2>/dev/null | grep ":${PORT} " | grep -i LISTENING | awk '{print $NF}')"
  PIDS="$PIDS $PORT_PIDS"
fi

# 去重并过滤非数字
UNIQUE_PIDS="$(echo $PIDS | tr ' ' '\n' | grep -E '^[0-9]+$' | sort -u)"

if [ -z "$UNIQUE_PIDS" ]; then
  echo "没有发现正在运行的后端进程。"
  rm -f "$PID_FILE"
  exit 0
fi

for pid in $UNIQUE_PIDS; do
  echo "结束进程 $pid ..."
  if command -v taskkill >/dev/null 2>&1; then
    # Windows：/T 连同子进程一起杀，正是 --reload 进程链需要的
    taskkill //PID "$pid" //T //F >/dev/null 2>&1 || true
  else
    kill "$pid" 2>/dev/null || true
  fi
done

rm -f "$PID_FILE"

# 验证端口是否释放
for _ in $(seq 1 10); do
  if ! curl -fsS "http://127.0.0.1:${PORT}/health/live" >/dev/null 2>&1; then
    echo "后端已停止，端口 $PORT 已释放。"
    exit 0
  fi
  sleep 1
done

echo "警告：端口 $PORT 仍有服务响应，请手动检查进程。"
exit 1
