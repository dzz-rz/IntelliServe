#!/usr/bin/env bash
# 从后端 FastAPI 导出 OpenAPI 契约，并生成前端 TS 类型到 frontend/packages/api-types。
#
# 前置条件：已在 frontend/ 下执行 `pnpm install`（api-types 的 devDependencies 已安装）。
set -euo pipefail

FRONTEND_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_ROOT="$(cd "$FRONTEND_ROOT/.." && pwd)"

# 1. 在 backend/ 导出 OpenAPI JSON（后端 uv 项目根在 backend/）
cd "$REPO_ROOT/backend"
uv run python scripts/export_openapi.py

# 2. 生成 frontend/packages/api-types/src/openapi.d.ts
#    说明：`pnpm --filter exec` 在部分 Windows 环境下解析 .bin 失败，
#    因此直接用 node 调用 openapi-typescript 的 CLI 入口。
cd "$FRONTEND_ROOT"
NODE_OPTIONS="--use-system-ca" node packages/api-types/node_modules/openapi-typescript/bin/cli.js \
  "$REPO_ROOT/backend/openapi.json" \
  -o packages/api-types/src/openapi.d.ts

echo "API 类型已生成：frontend/packages/api-types/src/openapi.d.ts"
