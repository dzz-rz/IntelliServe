# Docker Compose 基础设施部署实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 用本机 Docker Desktop 通过一个 `docker-compose.yml` 拉起 PostgreSQL 16、Redis 7、etcd、MinIO、Milvus 2.5.x Standalone 五个基础设施服务，数据用命名卷持久化，配置集中在 `.env`。

**Architecture:** 单 Compose 项目（`smart-customer-service`），五个服务共享默认网络；Milvus 依赖 etcd（元数据）与 MinIO（对象存储），通过 `depends_on: condition: service_healthy` 保证启动顺序。PostgreSQL 宿主端口映射到 5433，避让本机原生 PostgreSQL 17（5432）。api / web / worker 不在本次范围，编码阶段再追加。

**Tech Stack:** Docker Compose（Docker 29.9.2 / Compose v5.6.1）、PostgreSQL 16、Redis 7、etcd v3.5.16、MinIO、Milvus 2.5.x Standalone。

**Spec:** 设计结论来自 `docs/design/02.整体架构设计.md` §10.9、`docs/环境依赖清单.md` §2.1 / §5，以及 2026-12-01 与用户确认的短设计（PG 端口 5433、命名卷、经典账号、MinIO minioadmin、Redis 无密码）。

## Global Constraints

- 版本：PostgreSQL **16**、Redis **7**、Milvus **2.5.x Standalone**（文档锁定）。
- 端口：PG 宿主 **5433** → 容器 5432；Redis 6379；etcd 2379；MinIO 9000 / 控制台 9001；Milvus 19530 / 9091。
- 账号：PG `postgres / root / 库名 postgres`；MinIO `minioadmin / minioadmin`；Redis 本地开发不设密码。
- 持久化：全部使用 Docker 命名卷（`postgres_data`、`redis_data`、`etcd_data`、`minio_data`）；Milvus 无状态。
- 本机保留原生 PostgreSQL 17（服务 `postgresql-x64-17`），不得停止或修改。
- 当前目录**不是 Git 仓库**且用户未要求初始化：本计划不包含 `git init` / commit 步骤。
- 本次只部署五个基础设施服务，不新增 `api` / `web` / `worker`，不编写业务代码。
- 文档同步：端口表与 E-04 必须与 Compose 实际配置一致。

> **执行偏差（2026-12-01）**：
> - 镜像源故障（1ms.run EOF、daocloud TLS 超时、quay.io 超时、MinIO 官方 tag denied），无法拉取设计版本，实际改用本机已有镜像：Redis 6、Milvus v2.6.15、etcd v3.5.25、pgsty/minio:latest（MinIO RELEASE.2026-08-04）；PostgreSQL 仍为 16-alpine。
> - PostgreSQL 宿主端口最终为 **5434**（5432 被本机原生 PG 17 占用，5433 被旧容器占用）。
> - 五个容器已验证为 healthy；本文其余步骤保留为原始计划记录，实际版本以 `docker-compose.yml` 为准。

## Review Focus

- **宿主端口已被占用**（5433 / 6379 / 2379 / 9000 / 9001 / 19530 / 9091 任一）：`docker compose up` 应清晰失败，记录占用进程；Task 3 启动前用 `netstat` 预检。
- **Docker Desktop 引擎未启动**：`docker compose config` 仍可通过，但 `up` 会报命名管道错误；Task 3 第一步检查引擎。
- **镜像拉取失败**（Docker Hub 不可达 / Milvus tag 不存在）：`up` 报 `manifest unknown` 或超时；Task 3 单独拉取 Milvus 验证 tag，失败则降级到 `v2.5.4` 并记录。
- **数据卷首次初始化后的密码变更**：修改 `.env` 中的 `POSTGRES_*` 不会改变已初始化的库；Task 3 验证时只读校验，不擅自删卷。
- **Milvus 健康检查未通过 / 反复重启**：通常是 etcd、MinIO 未 health 或内存不足；Task 3 要求 `docker compose ps` 全部 healthy，否则收集 `docker compose logs` 再停。

---

### Task 1: 创建环境变量文件

**Files:**
- Create: `.env.example`
- Create: `.env`

**Interfaces:**
- Produces: 变量名 `POSTGRES_USER`、`POSTGRES_PASSWORD`、`POSTGRES_DB`、`POSTGRES_PORT`、`REDIS_PORT`、`ETCD_PORT`、`MINIO_ROOT_USER`、`MINIO_ROOT_PASSWORD`、`MINIO_PORT`、`MINIO_CONSOLE_PORT`、`MILVUS_PORT`、`MILVUS_METRICS_PORT`，供 Task 2 的 Compose 文件以 `${VAR:-default}` 读取。

- [ ] **Step 1: 写入 `.env.example`**

内容（同时包含应用连接串参考注释，变量值即默认值）：

```dotenv
# ===== PostgreSQL 16 =====
# 宿主端口 5433：本机原生 PostgreSQL 17 已占用 5432，容器避让
POSTGRES_USER=postgres
POSTGRES_PASSWORD=root
POSTGRES_DB=postgres
POSTGRES_PORT=5433

# ===== Redis 7 =====
REDIS_PORT=6379

# ===== etcd =====
ETCD_PORT=2379

# ===== MinIO =====
MINIO_ROOT_USER=minioadmin
MINIO_ROOT_PASSWORD=minioadmin
MINIO_PORT=9000
MINIO_CONSOLE_PORT=9001

# ===== Milvus 2.5.x Standalone =====
MILVUS_PORT=19530
MILVUS_METRICS_PORT=9091

# ===== 应用连接串参考（后端代码阶段使用，不是本 Compose 的变量） =====
# DATABASE_URL=postgresql+asyncpg://postgres:root@localhost:5433/postgres
# REDIS_URL=redis://localhost:6379/0
# MILVUS_URI=http://localhost:19530
```

- [ ] **Step 2: 复制为 `.env`**

Run: `cp .env.example .env`

Expected: 根目录出现 `.env`，内容与 `.env.example` 相同。

- [ ] **Step 3: 验证变量可被读取**

Run: `cd "E:/dzz/study/claudeCode1130" && set -a && . ./.env && set +a && echo "$POSTGRES_PORT $MINIO_ROOT_USER"`

Expected: 输出 `5433 minioadmin`。

---

### Task 2: 创建 docker-compose.yml

**Files:**
- Create: `docker-compose.yml`

**Interfaces:**
- Consumes: Task 1 的全部变量名。
- Produces: 容器名 `scs-postgres`、`scs-redis`、`scs-etcd`、`scs-minio`、`scs-milvus`；命名卷 `postgres_data`、`redis_data`、`etcd_data`、`minio_data`；服务名与容器名一致的关系：`postgres`、`redis`、`etcd`、`minio`、`milvus`（容器内通过服务名互相访问）。

- [ ] **Step 1: 写入 `docker-compose.yml`**

```yaml
name: smart-customer-service

services:
  postgres:
    image: postgres:16-alpine
    container_name: scs-postgres
    restart: unless-stopped
    environment:
      POSTGRES_USER: ${POSTGRES_USER:-postgres}
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:-root}
      POSTGRES_DB: ${POSTGRES_DB:-postgres}
    ports:
      - "${POSTGRES_PORT:-5433}:5432"
    volumes:
      - postgres_data:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U $${POSTGRES_USER} -d $${POSTGRES_DB}"]
      interval: 10s
      timeout: 5s
      retries: 5

  redis:
    image: redis:7-alpine
    container_name: scs-redis
    restart: unless-stopped
    command: ["redis-server", "--appendonly", "yes", "--appendfsync", "everysec"]
    ports:
      - "${REDIS_PORT:-6379}:6379"
    volumes:
      - redis_data:/data
    healthcheck:
      test: ["CMD", "redis-cli", "ping"]
      interval: 10s
      timeout: 5s
      retries: 5

  etcd:
    image: quay.io/coreos/etcd:v3.5.16
    container_name: scs-etcd
    restart: unless-stopped
    environment:
      ETCD_AUTO_COMPACTION_MODE: revision
      ETCD_AUTO_COMPACTION_RETENTION: "1000"
      ETCD_QUOTA_BACKEND_BYTES: "4294967296"
      ETCD_SNAPSHOT_COUNT: "50000"
    command: etcd -advertise-client-urls=http://etcd:2379 -listen-client-urls=http://0.0.0.0:2379 --data-dir /etcd
    ports:
      - "${ETCD_PORT:-2379}:2379"
    volumes:
      - etcd_data:/etcd
    healthcheck:
      test: ["CMD", "etcdctl", "endpoint", "health"]
      interval: 10s
      timeout: 5s
      retries: 5

  minio:
    image: minio/minio:RELEASE.2023-03-20T20-16-18Z
    container_name: scs-minio
    restart: unless-stopped
    environment:
      MINIO_ROOT_USER: ${MINIO_ROOT_USER:-minioadmin}
      MINIO_ROOT_PASSWORD: ${MINIO_ROOT_PASSWORD:-minioadmin}
    command: minio server /minio_data --console-address ":9001"
    ports:
      - "${MINIO_PORT:-9000}:9000"
      - "${MINIO_CONSOLE_PORT:-9001}:9001"
    volumes:
      - minio_data:/minio_data
    healthcheck:
      test: ["CMD", "curl", "-f", "http://localhost:9000/minio/health/live"]
      interval: 10s
      timeout: 5s
      retries: 5

  milvus:
    image: milvusdb/milvus:v2.5.10
    container_name: scs-milvus
    restart: unless-stopped
    command: ["milvus", "run", "standalone"]
    security_opt:
      - seccomp:unconfined
    environment:
      ETCD_ENDPOINTS: etcd:2379
      MINIO_ADDRESS: minio:9000
      MINIO_ACCESS_KEY_ID: ${MINIO_ROOT_USER:-minioadmin}
      MINIO_SECRET_ACCESS_KEY: ${MINIO_ROOT_PASSWORD:-minioadmin}
    ports:
      - "${MILVUS_PORT:-19530}:19530"
      - "${MILVUS_METRICS_PORT:-9091}:9091"
    depends_on:
      etcd:
        condition: service_healthy
      minio:
        condition: service_healthy
    healthcheck:
      test: ["CMD", "curl", "-f", "http://localhost:9091/healthz"]
      interval: 30s
      timeout: 10s
      retries: 5
      start_period: 90s

volumes:
  postgres_data:
  redis_data:
  etcd_data:
  minio_data:
```

- [ ] **Step 2: 静态校验 Compose 文件**

Run: `cd "E:/dzz/study/claudeCode1130" && docker compose config -q`

Expected: 无输出、退出码 0（此命令不需要 Docker 引擎运行）。

- [ ] **Step 3: 检查变量插值结果**

Run: `cd "E:/dzz/study/claudeCode1130" && docker compose config | grep -E 'published: "?(5433|5432|6379|2379|9000|9001|19530|9091)'`

Expected: 输出中包含 `published` 为 5433、6379、2379、9000、9001、19530、9091 的映射（5433 对应 postgres 的 target 5432）。

---

### Task 3: 启动并验证五个服务

**Files:**
- 无文件改动；运行时验证。

**Interfaces:**
- Consumes: Task 2 的 `docker-compose.yml` 与 Task 1 的 `.env`。
- Produces: 全部容器处于 `healthy` 状态的运行环境，供后续编码阶段连接。

- [ ] **Step 1: 确认 Docker 引擎已运行**

Run: `docker info >/dev/null 2>&1 && echo ENGINE_OK || echo ENGINE_DOWN`

Expected: `ENGINE_OK`。若为 `ENGINE_DOWN`，请用户启动 Docker Desktop 后重试，不要自行安装或修改 Docker 配置。

- [ ] **Step 2: 预检宿主端口占用**

Run: `netstat -ano | grep -E 'LISTENING' | grep -E ':(5433|6379|2379|9000|9001|19530|9091)\s' || echo "PORTS_FREE"`

Expected: `PORTS_FREE`。若有占用，报告进程名/PID 并暂停，等用户决定，不要擅自杀进程。

- [ ] **Step 3: 单独拉取 Milvus 镜像验证 tag 存在**

Run: `docker pull milvusdb/milvus:v2.5.10`

Expected: 拉取成功。若报 `manifest unknown`，将 `docker-compose.yml` 中镜像改为 `milvusdb/milvus:v2.5.4` 后重试；若报网络超时，报告用户（可能需要配置 Docker Desktop 镜像源），不要连续重试超过 2 次。

- [ ] **Step 4: 启动全部服务**

Run: `cd "E:/dzz/study/claudeCode1130" && docker compose up -d`

Expected: 五个容器创建并启动，命令退出码 0。

- [ ] **Step 5: 等待并确认健康状态**

Run: `cd "E:/dzz/study/claudeCode1130" && docker compose ps`

Expected: `scs-postgres`、`scs-redis`、`scs-etcd`、`scs-minio`、`scs-milvus` 全部为 `Up ... (healthy)`。若 Milvus 仍在启动，等待 `start_period` 90s 后重复；超过 5 分钟仍不健康，执行 `docker compose logs --tail=100 milvus etcd minio` 并报告。

- [ ] **Step 6: 逐服务连通性验证**

Run:

```bash
docker exec scs-postgres pg_isready -U postgres -d postgres
docker exec scs-redis redis-cli ping
docker exec scs-etcd etcdctl endpoint health
curl -fsS http://localhost:9000/minio/health/live && echo " MINIO_OK"
curl -fsS http://localhost:9091/healthz
```

Expected: PG 输出 `accepting connections`；Redis 输出 `PONG`；etcd 输出 `... is healthy: successfully committed proposal`；MinIO 返回 200；Milvus 返回 `OK`（或 200）。

- [ ] **Step 7: 记录失败处理（仅在异常时执行）**

若任一服务不健康：保留容器现场，执行 `docker compose ps -a` 与 `docker compose logs --tail=200 <service>`，将关键错误回报用户；未经确认不执行 `docker compose down -v`（会删除命名卷数据）。

---

### Task 4: 同步文档

**Files:**
- Modify: `docs/环境依赖清单.md` §5 端口表（PostgreSQL 行）
- Modify: `docs/环境依赖清单.md` §8 待确认项（E-04 行）
- Modify: `docs/环境依赖清单.md` §2.1 基础设施表（Docker Compose 行或备注，标注 PG 宿主 5433）

**Interfaces:**
- Consumes: Task 2 确定的端口映射。
- Produces: 文档与实际 Compose 配置一致，后续编码阶段按 5433 写连接串。

- [ ] **Step 1: 更新 §5 端口表 PostgreSQL 行**

将：

```markdown
| PostgreSQL | 5432 | 本地已有实例时需避让 |
```

改为：

```markdown
| PostgreSQL | 5433（容器 5432） | 本机原生 PostgreSQL 17 已占用 5432，容器映射到 5433；连接串写 5433 |
```

- [ ] **Step 2: 更新 §8 E-04**

将：

```markdown
| E-04 | 是否已有可复用的 PostgreSQL / Redis 实例，还是全部走 Compose | 影响端口与数据隔离 |
```

改为：

```markdown
| E-04 | 已确认：PostgreSQL / Redis 全部走 Compose；本机原生 PostgreSQL 17（5432）保留，容器 PG 映射 5433 | 已解决（2026-12-01） |
```

- [ ] **Step 3: 在 §2.1 Docker 行补充端口约定**

将 Docker Engine + Compose 插件行的「用途」列由：

```markdown
承载全部基础设施
```

改为：

```markdown
承载全部基础设施；容器 PostgreSQL 映射宿主 5433（本机 PG 17 占用 5432）
```

- [ ] **Step 4: 校验文档无遗留 5432 直连描述**

Run: `grep -n "5432" "E:/dzz/study/claudeCode1130/docs/环境依赖清单.md"`

Expected: 出现的 5432 均在「容器内端口 / 本机实例占用」语境中，没有「连接 5432」的遗留描述。

---

## 执行后自检

- [ ] `docker compose config -q` 退出码为 0。
- [ ] `docker compose ps` 五服务全部 healthy。
- [ ] 5433、6379、2379、9000、9001、19530、9091 均有监听。
- [ ] `.env` 与 `.env.example` 变量一致；`.env` 未被提交（当前目录非 Git 仓库）。
- [ ] `docs/环境依赖清单.md` 已同步 5433 与 E-04。
- [ ] 未创建 api / web / worker 服务，未编写业务代码。
