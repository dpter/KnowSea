#!/usr/bin/env bash
# 启动知海 KnowSea 后端
# 用法：
#   bash scripts/start.sh              前台启动并实时打印日志（Ctrl+C 停止）
#   bash scripts/start.sh --foreground 同默认前台模式
#   bash scripts/start.sh --background 后台启动（日志写入 logs/）
#   bash scripts/logs.sh               查看后台运行的实时日志
# 仅 Git Bash 可用；WSL 请用 PowerShell 脚本 start.ps1。
set -euo pipefail

if grep -qi microsoft /proc/version 2>/dev/null; then
  echo "检测到 WSL 环境：WSL 的 localhost 与 Windows 不互通，本脚本会探活失败。"
  echo "请在 PowerShell 中改用：.\\scripts\\start.ps1"
  exit 1
fi

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

FOREGROUND=1
case "${1:-}" in
  ""|-f|--foreground) ;;
  -b|--background) FOREGROUND=0 ;;
  *)
    echo "用法：bash scripts/start.sh [-f|--foreground | -b|--background]"
    exit 1
    ;;
esac

PY="knowsea/Scripts/python.exe"
PID_FILE="data/uvicorn.pid"
LOG_FILE="logs/uvicorn.log"
PORT=8000

if [ ! -f "$PY" ]; then
  echo "找不到虚拟环境 Python：$PY"
  echo "请先在项目根目录执行：uv venv knowsea --python 3.12 && uv pip install --python knowsea/Scripts/python.exe -r requirements.txt"
  exit 1
fi

# 已经有一个由本脚本启动的实例在跑？
if [ -f "$PID_FILE" ]; then
  OLD_PID="$(cat "$PID_FILE")"
  if kill -0 "$OLD_PID" 2>/dev/null; then
    echo "后端已在运行（PID $OLD_PID），无需重复启动。"
    echo "如需重启请先执行：bash scripts/stop.sh"
    exit 0
  fi
fi

# 端口被别的进程占用？
if netstat -ano 2>/dev/null | grep ":${PORT} " | grep -q LISTENING; then
  echo "端口 $PORT 已被占用，请先执行：bash scripts/stop.sh"
  exit 1
fi

# Check the interpreter used below, not the Python on PATH.
if ! "$PY" -c 'from langgraph.graph import StateGraph' >/dev/null 2>&1; then
  echo "当前 KnowSea 虚拟环境无法导入 LangGraph，请先同步后端依赖："
  echo "  uv pip install --python knowsea/Scripts/python.exe -r requirements.txt"
  exit 1
fi

mkdir -p data logs

if [ "$FOREGROUND" -eq 1 ]; then
  echo "前台模式启动，日志直接输出到当前终端；按 Ctrl+C 停止。"
  export LOG_CONSOLE_ENABLE=true PYTHONUNBUFFERED=1
  exec "$PY" -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT" --reload
fi

# --reload 会派生父子进程，关闭时需杀整棵树。
# 注意：Git Bash 里 $! 拿到的是 shell 层 PID，和 Windows 实际 uvicorn PID 不同，
# 所以 stop.sh 还会在 8000 端口上兜底查找真实进程，两处一起清理。
nohup "$PY" -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT" --reload \
  > "$LOG_FILE" 2>&1 &
echo $! > "$PID_FILE"

echo "正在启动后端（PID $(cat "$PID_FILE")）..."
for _ in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:${PORT}/health/live" >/dev/null 2>&1; then
    echo "启动成功："
    echo "  接口文档    http://127.0.0.1:${PORT}/docs"
    echo "  健康检查    http://127.0.0.1:${PORT}/health/live"
    echo "  本地前端    http://127.0.0.1:5173"
    echo "  实时日志    bash scripts/logs.sh"
    echo "  结构化日志  logs/app.log"
    echo "  uvicorn 日志 $LOG_FILE"
    exit 0
  fi
  sleep 1
done

echo "启动超时，请查看日志：$LOG_FILE"
exit 1
