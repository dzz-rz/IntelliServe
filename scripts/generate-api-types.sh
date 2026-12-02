#!/usr/bin/env bash
# 从后端 FastAPI 导出 OpenAPI 契约并生成 TS 类型到 packages/api-types。
#
# 前置条件：已执行 `pnpm install`（api-types 的 devDependencies 已安装）。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# 1. 导出 OpenAPI JSON 到仓库根目录 openapi.json
uv run python scripts/export_openapi.py

# 2. 生成 packages/api-types/src/openapi.d.ts
#    说明：`pnpm --filter exec` 在部分 Windows 环境下解析 .bin 失败，
#    因此直接用 node 调用 openapi-typescript 的 CLI 入口。
NODE_OPTIONS="--use-system-ca" node packages/api-types/node_modules/openapi-typescript/bin/cli.js \
  openapi.json \
  -o packages/api-types/src/openapi.d.ts

echo "API 类型已生成：packages/api-types/src/openapi.d.ts"
