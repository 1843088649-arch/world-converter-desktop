#!/usr/bin/env bash
# 启动转换器 Web 服务（本地运行）
set -e
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$DIR/.." && pwd)"
VENV="$ROOT/.venv312"

if [ ! -x "$VENV/bin/python" ]; then
    echo "未找到虚拟环境 $VENV，请先安装依赖（见 README.md）。" >&2
    exit 1
fi

PORT="${1:-5000}"
echo "启动转换器 Web 服务：http://127.0.0.1:${PORT}"
exec "$VENV/bin/python" "$DIR/web/server.py" --port "$PORT"
