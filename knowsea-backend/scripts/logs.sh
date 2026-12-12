#!/usr/bin/env bash
# 实时查看 KnowSea 后端日志。
# 用法：
#   bash scripts/logs.sh           同时跟踪结构化日志与 uvicorn 日志
#   bash scripts/logs.sh --app     只看结构化日志 logs/app.log
#   bash scripts/logs.sh --uvicorn 只看 uvicorn 日志 logs/uvicorn.log
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

APP_LOG="logs/app.log"
UVICORN_LOG="logs/uvicorn.log"
mkdir -p logs
touch "$APP_LOG" "$UVICORN_LOG"

case "${1:-}" in
  --app)
    echo "跟踪结构化日志：$APP_LOG（Ctrl+C 退出）"
    exec tail -f -n 60 "$APP_LOG"
    ;;
  --uvicorn)
    echo "跟踪 uvicorn 日志：$UVICORN_LOG（Ctrl+C 退出）"
    exec tail -f -n 60 "$UVICORN_LOG"
    ;;
  "")
    echo "同时跟踪：$APP_LOG 与 $UVICORN_LOG（Ctrl+C 退出）"
    exec tail -f -n 40 "$APP_LOG" "$UVICORN_LOG"
    ;;
  *)
    echo "用法：bash scripts/logs.sh [--app|--uvicorn]"
    exit 1
    ;;
esac
