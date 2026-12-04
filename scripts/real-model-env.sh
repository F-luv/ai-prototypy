#!/bin/bash
# 真实模型验收环境的入口。做什么、怎么保护数据，见 real_model_env.py。
set -euo pipefail
command -v python3 >/dev/null || { echo "缺少 python3，请先安装"; exit 1; }
exec python3 "$(dirname "$0")/real_model_env.py" "$@"
