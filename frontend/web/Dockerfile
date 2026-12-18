# syntax=docker/dockerfile:1
# 前端镜像：Node 构建静态文件，Nginx 托管并反代 /api。
# 构建上下文必须是 frontend/（web 依赖 workspace 中的 packages/api-types）：
#   docker build -f web/Dockerfile -t scs-web ./frontend

ARG NODE_VERSION=22
ARG NGINX_VERSION=1.27

# ===== 构建阶段：安装 pnpm workspace 依赖并编译 =====
FROM node:${NODE_VERSION}-alpine AS build

ARG PNPM_VERSION=9.15.0

RUN corepack enable && corepack prepare "pnpm@${PNPM_VERSION}" --activate

WORKDIR /app

# 先复制清单文件，命中依赖缓存
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
COPY packages/api-types/package.json packages/api-types/
COPY web/package.json web/
RUN pnpm install --frozen-lockfile

# 再复制源码并构建
COPY packages ./packages
COPY web ./web
RUN pnpm --filter web build

# ===== 运行阶段：Nginx 托管静态文件 =====
FROM nginx:${NGINX_VERSION}-alpine AS runtime

RUN rm -f /etc/nginx/conf.d/default.conf

COPY web/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/web/dist /usr/share/nginx/html

EXPOSE 80

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD wget -qO- http://127.0.0.1/healthz || exit 1
