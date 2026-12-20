#!/usr/bin/env bash
# 快捷运行脚本：自动使用项目内 .venv312 虚拟环境
set -e
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$DIR/.." && pwd)"
VENV="$ROOT/.venv312"

if [ ! -x "$VENV/bin/python" ]; then
    echo "未找到虚拟环境 $VENV，请先安装依赖（见 README.md）。" >&2
    exit 1
fi

exec "$VENV/bin/python" "$DIR/converter.py" "$@"
