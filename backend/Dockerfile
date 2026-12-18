# syntax=docker/dockerfile:1
# 后端镜像：基于 uv 锁文件安装依赖，多阶段构建分离构建产物与运行环境。
# 构建上下文为 backend/：
#   docker build -t scs-api .
# 运行：uvicorn app.main:app --host 0.0.0.0 --port 8000

ARG PYTHON_VERSION=3.12

# ===== 构建阶段：安装依赖并复制源码 =====
FROM python:${PYTHON_VERSION}-slim AS builder

# 国内 ECS 拉取依赖较慢时，可在构建时覆盖：
#   docker build --build-arg PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple .
ARG PIP_INDEX_URL=https://pypi.org/simple
ARG UV_VERSION=0.12.5

ENV PIP_INDEX_URL=${PIP_INDEX_URL} \
    UV_INDEX_URL=${PIP_INDEX_URL} \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

RUN pip install --no-cache-dir "uv==${UV_VERSION}"

WORKDIR /app

# 先只复制依赖清单，让依赖层在源码变化时仍可复用缓存
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# 再复制运行所需源码：应用、迁移、演示脚本与种子数据
COPY app ./app
COPY alembic ./alembic
COPY alembic.ini ./
COPY scripts ./scripts
COPY data ./data
RUN uv sync --frozen --no-dev

# ===== 运行阶段：只保留虚拟环境与源码 =====
FROM python:${PYTHON_VERSION}-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:${PATH}"

WORKDIR /app

RUN groupadd --system app && useradd --system --gid app --no-create-home app

COPY --from=builder --chown=app:app /app /app

USER app

EXPOSE 8000

# 健康检查只读取 OpenAPI 文档，不触发业务逻辑
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/openapi.json', timeout=3)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
