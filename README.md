# 智能客服项目

面向已登录顾客的智能客服：在同一个会话页面里完成商品咨询、订单查询与售后办理。售后是既有子域；本期新增商品咨询（售前 + 售后商品信息、RAG 检索、商品卡与售后衔接）。

> 当前阶段：**设计与文档完成，尚未编写业务代码**。仓库按前后端拆分：后端全部在 `backend/`（`app/`、`alembic/`、`tests/`、`scripts/`、`data/`，依赖与容器编排 `pyproject.toml` / `uv.lock` / `docker-compose.yml` / `Dockerfile` / `.env` 也都在 `backend/`），前端全部在 `frontend/`（`web/`、`packages/api-types`、`prototype/`，`web/Dockerfile` 与 `web/nginx.conf` 负责容器化托管）；仓库根目录只保留 `frontend/`、`backend/`、`docs/`、部署脚本与 README。

## 文档索引

### 需求

| 文档 | 说明 |
|---|---|
| `docs/售后对话页需求文档.md` | 售后子域需求（退货、直接退款、订单查询、售后 FAQ） |
| `docs/商品咨询需求文档.md` | 商品咨询需求（本次新增） |

### 设计

| 文档 | 说明 |
|---|---|
| `docs/design/01.功能模块梳理.md` | 业务模块划分；含商品咨询扩展 |
| `docs/design/02.整体架构设计.md` | 技术选型、分层、模块架构；含 Milvus / BGE-M3 扩展 |
| `docs/design/03.数据库设计.md` | 表、字段、约束、索引；含商品/知识表扩展 |
| `docs/design/04.API接口设计.md` | REST + SSE 契约；含商品卡/候选项扩展 |
| `docs/design/05.设计方案评审结果.md` | 售后设计评审 + 商品咨询设计评审 |

### 专项设计与计划

| 文档 | 说明 |
|---|---|
| `docs/superpowers/specs/2026-12-01-智能客服-商品咨询-design.md` | 商品咨询完整设计（已确认） |
| `docs/superpowers/plans/2026-12-01-智能客服-商品咨询.md` | 商品咨询实施计划（待执行） |
| `docs/superpowers/plans/售后对话页实施计划.md` | 售后基线实施计划（前置） |

### 资料与原型

| 路径 | 说明 |
|---|---|
| `docs/环境依赖清单.md` | 编码/运行所需的软件、依赖库、外部服务与准备顺序（按售后基线 / 商品咨询分阶段） |
| `docs/资料库.pdf` | 商品知识语料（17 页，12 个商品；示例资料） |
| `docs/资料库.html` | 资料库可编辑源文件 |
| `frontend/prototype/` | 售后对话纯前端原型（v0.8，13 个演示场景） |
| `backend/data/mock-orders.json` | 售后演示订单 |
| `backend/data/mock-products.json`（规划） | 商品目录种子，待实施阶段生成 |
| `backend/scripts/sql/schema.sql` | 售后基线建表脚本；商品/知识表待同步 |

## 开发命令（uv + pnpm）

仓库按前后端拆分：后端全部在 `backend/`，由 **uv** 管理（`backend/.python-version` 锁定 Python 3.12，`backend/uv.lock` 锁定依赖）；前端全部在 `frontend/`，由 **pnpm** 管理（`frontend/pnpm-workspace.yaml`、`frontend/pnpm-lock.yaml`）。`docker compose` 命令也在 `backend/` 下执行（compose 文件与 `.env` 同在该目录，compose 会自动读取）。

### 全栈容器（在 `backend/` 下执行）

| 命令 | 作用 |
|---|---|
| `docker compose up -d` | 构建并启动全部服务（web / api / worker + 基础设施）；`migrate` 一次性任务自动执行 Alembic 迁移并写入演示种子 |
| `docker compose up -d --build` | 代码变更后重新构建镜像再启动 |
| `docker compose logs -f api` | 查看 API 日志 |
| `docker compose down` | 停止并移除容器（保留数据卷） |

启动后：前端 <http://localhost:5173>（Nginx 托管并反代 `/api`），API <http://localhost:8000>（文档 `/docs`）。

### 后端本地运行与依赖（在 `backend/` 下执行）

| 命令 | 作用 |
|---|---|
| `docker compose up -d postgres redis` | 只启动本地数据库与缓存依赖（后端用 uvicorn 本地运行） |
| `docker compose up -d etcd minio milvus` | 启动检索依赖（商品咨询阶段） |
| `uv sync --frozen` | 安装后端依赖 |
| `uv run uvicorn app.main:app --host 0.0.0.0 --port 8000` | 启动 API（8000 端口） |
| `uv run arq app.infra.arq.WorkerSettings` | 启动 ARQ worker |
| `uv run alembic upgrade head` | 执行数据库迁移 |
| `uv run python scripts/seed.py` / `uv run python scripts/reset_demo.py` | 演示种子 / 重置演示数据 |
| `uv run python scripts/export_openapi.py` | 导出 OpenAPI 到 `backend/openapi.json` |
| `uv run pytest tests/unit -v` | 后端单元测试 |
| `uv run pytest tests/unit && uv run pytest tests/integration tests/e2e -m integration -v` | 后端单元 + 集成 + E2E |

### 前端（在 `frontend/` 下执行）

| 命令 | 作用 |
|---|---|
| `pnpm install` | 安装前端依赖（含 `frontend/packages/api-types`） |
| `pnpm dev` | 启动 Vite（5173 端口） |
| `pnpm build` | 类型检查 + 生产构建 |
| `pnpm test` | 前端 Vitest |
| `pnpm e2e` | 前端 Playwright |
| `pnpm api-types` | 调用 `backend/` 后端导出 OpenAPI，并生成前端 TS 类型 |

## 技术路线（设计层面）

- 前端：Vue 3 + TypeScript + Vite + Pinia + Vue Router。
- 后端：Python 3.12 + FastAPI + Pydantic v2 + SQLAlchemy 2.0 + Alembic。
- 数据：PostgreSQL 16（事实源）+ Redis 6 + ARQ（幂等、延迟流转、巡检）。
- 检索：Milvus 2.6 Standalone（商品名索引、知识切片索引）+ 本地 BGE-M3（dense 1024 + sparse）。
- 交互：REST 命令 + SSE 事件。
- 部署：Docker Compose（web / api / worker / postgres / redis / etcd / minio / milvus）。

## 关键边界

- 价格、库存、可选颜色/尺码只来自结构化商品库；PDF 只承载描述性知识。
- 只答商品目录内的商品；未命中明确兜底，不编造。
- 商品咨询只读，不创建/不挂起/不推进售后任务。
- 不做商品对比、推荐、评价摘要、人工客服工作台、文档上传界面。
- 不创建物理外键；用户隔离与关联一致性由应用层事务保证。

## 下一步

1. 先执行 `docs/superpowers/plans/售后对话页实施计划.md`，落地售后基线。
2. 再执行 `docs/superpowers/plans/2026-12-01-智能客服-商品咨询.md`，落地商品咨询增量。
3. 本阶段只完成文档，不写业务代码。
