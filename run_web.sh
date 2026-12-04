#!/bin/bash
# 启动网页服务。路径配置与流水线相同（cf1.sh / config.local.sh / 环境变量）。
#   WEB_HOST（默认 0.0.0.0）、WEB_PORT（默认 8000）
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/cf1.sh" > /dev/null
cd "$base_dir"
# 模型只加载一次，只能用 1 个 worker；推理很快，单进程足够
exec "$pypath" -m uvicorn web.app:app --host "${WEB_HOST:-0.0.0.0}" --port "${WEB_PORT:-8000}" --workers 1
