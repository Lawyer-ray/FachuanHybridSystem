#!/usr/bin/env bash
# 运行/构建 Linux 原生客户端（在 Ubuntu 桌面会话里用）
set -euo pipefail
cd "$(dirname "$0")/.."
export FACHUAN_API_BASE_URL="${FACHUAN_API_BASE_URL:-http://127.0.0.1:8002/api/v1}"
export FACHUAN_WEB_URL="${FACHUAN_WEB_URL:-http://127.0.0.1:5090}"
# 验收自动登录（可选）：export FACHUAN_DEV_LOGIN='用户名:密码'
cargo run -p fachuan-shell -- "$@"
