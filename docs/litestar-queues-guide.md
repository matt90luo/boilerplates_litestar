# `litestar-queues[advanced-alchemy]` 原理解析、配置指南与故障排查

本文针对本项目中运行 `uv run app run --reload --host 0.0.0.0 --port 8000` 时出现的 `MemoryChannelsBackend` 报错进行根因分析，并系统梳理 `litestar-queues[advanced-alchemy]` 的核心概念、在 Litestar 中的配置与协作方式、常用 CLI 以及典型应用场景。

> 环境版本参考：`litestar 2.25.0`、`litestar-queues 0.14.0`、`advanced-alchemy 1.13.0b5`。

---

## 1. 错误日志分析与根因定位

### 1.1 报错现象

启动服务后，在整 15 分钟（如 `09:15:00`）即使没有发起任何 HTTP 请求，控制台也会连续出现两次如下警告与堆栈：

```text
2026-12-07T09:15:00.119602Z [warning  ] Queue event publish failed
Traceback (most recent call last):
  File ".../litestar_queues/events/publisher.py", line 222, in _deliver_live
    await self._sink.publish(event, channels=channels)
  File ".../litestar_queues/events/channels_sink.py", line 92, in publish
    await self._publish_one(event_chunk, channels=channels)
  File ".../litestar_queues/events/channels_sink.py", line 125, in _publish_one
    await result
  File ".../litestar/channels/backends/memory.py", line 40, in publish
    raise RuntimeError("Backend not yet initialized. Did you forget to call on_startup?")
RuntimeError: Backend not yet initialized. Did you forget to call on_startup?
queue_event_id=... queue_event_type=task.completed
```

### 1.2 为什么会报错？（完整调用链）

根本原因只有一句话：**项目中把一个未接入应用生命周期的裸 `MemoryChannelsBackend` 实例传给了 `QueueEventsConfig`，导致它的 `on_startup()` 从未被调用。**

逐步拆解如下：

1. **为什么没发请求也会触发 `task.completed`？**
   - 在 `src/app/lib/settings.py` 中，`QueueSettings.PLACEMENT` 默认值为 `"asgi"`。
   - 使用 `uv run app run` 启动时，`QueuePlugin._lifespan` 会在 ASGI 进程内自动启动一个嵌入式 `Worker`（`asyncio.create_task(self._worker.start())`），并初始化所有定时任务。
   - 项目中注册了两个定时任务：
     - `system.scheduler_canary`（`src/app/domain/system/jobs/_maintenance.py`，`cron="*/5 * * * *"`，每 5 分钟执行一次）
     - `accounts.refresh_oauth_tokens`（`src/app/domain/accounts/jobs/_oauth_refresh.py`，`cron="*/15 * * * *"`，每 15 分钟执行一次）
   - 在 `09:15:00` 时刻，这两个定时任务同时触发并执行完成，因此分别产生了两条 `task.completed` 事件。

2. **事件发布时发生了什么？**
   - 在 `src/app/lib/settings.py`（第 274-275 行），队列事件配置直接构造了一个裸 `MemoryChannelsBackend` 实例：
     ```python
     def _events_config(self, ...) -> QueueEventsConfig:
         return QueueEventsConfig(
             channels=MemoryChannelsBackend(history=100),
             delivery=EventDeliveryConfig(
                 publish_task_channel=True,
                 publish_global_lifecycle=True,
             ),
             ...
         )
     ```
   - 在 `litestar_queues/plugin.py`（第 197 行），`QueuePlugin.on_app_init()` 创建事件发布器时：
     ```python
     self._event_publisher = self._config.get_event_publisher(
         channels_backend=self._auto_channels_backend
     )
     ```
     注意此处**没有**传入 `manage_channels_lifecycle=True`（默认值为 `False`）。
   - `ChannelsQueueEventSink` 的设计约定是：**在 Web 应用进程内，Channels 后端的生命周期由应用注册的 `ChannelsPlugin` 托管**（只有独立 Worker 进程调用 `QueuePlugin.create_worker_service()` 时，才会设置 `manage_channels_lifecycle=True` 由 Sink 自己调用 `on_startup()` / `on_shutdown()`）。
   - 查看 `litestar_queues/events/channels_sink.py`（第 63-74 行）：
     ```python
     async def open(self) -> None:
         if not self._manage_lifecycle or self._lifecycle_opened:
             return
         ...
     ```
     由于 `_manage_lifecycle` 为 `False`，`ChannelsQueueEventSink.open()` 直接返回，不会调用 `MemoryChannelsBackend.on_startup()`。

3. **为什么 `ChannelsPlugin` 也没有帮它启动？**
   - 检查 `src/app/server/plugins.py` 的 `build_plugins()`，插件列表中**并没有注册 `ChannelsPlugin`**。
   - 于是整个应用启动过程中，没有任何地方调用过 `await MemoryChannelsBackend.on_startup()`，导致 `MemoryChannelsBackend._queue` 始终为 `None`。
   - 当任务完成并尝试发布 `task.completed` 事件时，进入 `litestar/channels/backends/memory.py`（第 39-40 行）：
     ```python
     if not self._queue:
         raise RuntimeError("Backend not yet initialized. Did you forget to call on_startup?")
     ```
     直接抛出 `RuntimeError`。

### 1.3 影响评估

- **不影响任务本身执行**：`EventDeliveryConfig.strict` 默认为 `False`，`QueueEventPublisher._deliver_live()` 会捕获该异常并仅输出 `warning` 日志。任务的数据库状态更新、返回值写入以及 `queue_task_event_history` 表中的事件历史记录仍然正常完成。
- **影响实时事件流**：客户端通过 SSE / WebSocket 订阅 `/api/queues/events` 时，无法收到实时推送的任务生命周期和进度事件。

### 1.4 修复方案

#### 方案 A（推荐，适用于单进程 / 开发环境 `placement="asgi"`）：注册 `ChannelsPlugin`

1. 在 `src/app/config.py` 中创建共享的 `ChannelsPlugin` 实例：
   ```python
   from litestar.channels import ChannelsPlugin
   from litestar.channels.backends.memory import MemoryChannelsBackend

   channels = ChannelsPlugin(
       backend=MemoryChannelsBackend(history=100),
       arbitrary_channels_allowed=True,
   )
   ```
   > **为什么必须设置 `arbitrary_channels_allowed=True`？**
   > `litestar-queues` 使用动态频道名（例如 `litestar_queues:task:<task_id>:events`），`QueuePlugin._verify_stream_channels_source()` 会在启动时强制检查该参数，未开启会直接抛 `QueueConfigurationError`。

2. 在 `src/app/server/plugins.py` 的 `build_plugins()` 中，将 `ChannelsPlugin` 注册在 **`QueuePlugin` 之前**：
   ```python
   plugins: list[PluginProtocol] = [
       StructlogPlugin(config=config.log),
       SQLAlchemyPlugin(config=config.alchemy),
       EmailPlugin(config=resolved_email),
       config.channels,  # 必须在 QueuePlugin 之前注册
       QueuePlugin(config=queue_config or config.queues),
       ...
   ]
   ```
   > **为什么顺序必须在 `QueuePlugin` 之前？**
   > Litestar 的 lifespan 退出遵循 **LIFO（后进先出）** 顺序。`ChannelsPlugin` 先注册，意味着停机时会**先排空并关闭 `QueuePlugin` 的 Worker，再关闭 `ChannelsPlugin`**，避免优雅停机期间产生的收尾事件打到已关闭的 Channels 上。`QueuePlugin._validate_channels_shutdown_order()` 也会在启动时校验这一顺序。

3. 在 `src/app/lib/settings.py` 的 `QueueSettings._events_config()` 中，移除裸的 `channels=MemoryChannelsBackend(history=100)`（设为 `channels=None` 或省略即可），让 `QueuePlugin` 通过 `_find_registered_channels_plugin()` 自动发现并复用应用注册的 `ChannelsPlugin`。

#### 方案 B（适用于生产环境多进程 / 独立 Worker `placement="external"` 或 `"server"`）

`MemoryChannelsBackend` 仅存在于单个进程的内存中，**无法跨进程通信**。如果 Worker 运行在独立进程或独立容器中（例如本项目 `deploy/docker/Dockerfile.worker` 使用 `QUEUES_PLACEMENT=external`），需要替换为跨进程的 Channels 后端（例如 `RedisChannelsPubSubBackend` 或 `RedisChannelsStreamBackend`），同样通过 `ChannelsPlugin(..., arbitrary_channels_allowed=True)` 注册。

#### 方案 C（如果当前不需要实时推送）

若仅需在数据库保存任务与事件历史，不需要 SSE/WebSocket 实时推送，可以在 `QueueEventsConfig` 中将 `delivery=None` 且 `stream=None`（环境变量设 `QUEUES_STREAM_ENABLED=false`），仅保留 `history=EventHistoryConfig(...)`。

---

## 2. `litestar-queues[advanced-alchemy]` 核心概念

`litestar-queues` 是 Litestar 生态的原生异步任务队列插件，设计目标是**以最少的基础设施依赖提供生产级任务队列、定时调度、进度追踪与事件流能力**。安装 `[advanced-alchemy]` 扩展后，可以直接复用应用已有的 SQLAlchemy / PostgreSQL 数据库作为队列存储，无需额外维护 Redis 或 RabbitMQ。

### 2.1 核心组件一览

| 概念 | 对应类 / API | 职责说明 |
| --- | --- | --- |
| **Queue（队列）** | `queue="emails"` 等字符串名称 | 任务的逻辑分区与隔离通道。不同业务放入不同队列，避免慢任务阻塞快任务（例如邮件队列与报表队列隔离）。 |
| **Task（任务）** | `@task(...)` | 被装饰的异步函数，声明任务名、所属队列、重试策略、去重规则、Cron 定时表达式等元数据。 |
| **Queue Backend（队列存储后端）** | `SQLAlchemyBackendConfig` | 负责任务的持久化、状态流转、并发安全领取（PostgreSQL `FOR UPDATE SKIP LOCKED`）、去重锁和 `LISTEN/NOTIFY` 唤醒。 |
| **Execution Backend（执行后端）** | `"local"` / `"immediate"` / 云托管后端 | 决定任务如何被派发执行：`"local"` 由 Worker 消费；`"immediate"` 在入队时同步内联执行（常用于单元测试）；也可对接 Cloud Tasks、SQS、Pub/Sub、RabbitMQ、Kafka。 |
| **Worker（工作进程）** | `Worker` / `WorkerConfig` | 负责从队列中批量领取任务、控制并发度、执行任务函数、发送心跳、处理重试与优雅停机。 |
| **QueueService（队列服务）** | `QueueService` | 业务代码操作队列的统一入口（入队 `enqueue`、查询 `list_tasks` / `get_task`、取消 `cancel_task`、初始化定时任务等），通过 Litestar DI 自动注入。 |
| **TaskContext（任务上下文）** | `get_current_task_context()` | 在任务函数内部获取当前运行上下文，用于上报执行进度 `await context.progress(...)` 和结构化日志 `await context.log(...)`。 |
| **Events & Stream（事件与流）** | `QueueEventsConfig` / `EventStreamConfig` | 将任务的生命周期（入队、开始、进度、日志、完成、失败、取消）写入历史表，并通过 Litestar Channels 实时推送到 SSE / WebSocket。 |
| **Maintenance（队列维护）** | `QueueMaintenanceConfig` | 周期性回收失联 Worker 遗留的僵死任务（`stale_after`）、清理过期终态记录（`terminal_retention`）及修复调度。 |

### 2.2 Worker 的三种部署模式（`WorkerPlacement`）

这是理解 `litestar-queues` 与 Litestar 如何配合的关键概念，通过 `WorkerConfig(placement=...)`（本项目环境变量 `QUEUES_PLACEMENT`）控制：

| 模式 | 运行位置 | 适用场景 | 优缺点与注意事项 |
| --- | --- | --- | --- |
| **`"asgi"`**（本项目默认） | 在每个 ASGI Web 进程内部以 `asyncio.Task` 启动一个 Worker | 本地开发、单实例轻量部署 | **开箱即用**，只需启动 Web 服务即可消费任务；但多 Web Worker 时会启动多个队列 Worker，且重任务可能与 HTTP 请求争抢事件循环 CPU。 |
| **`"server"`**（库默认） | 由 `litestar run` 的 `server_lifespan` 额外拉起**唯一一个**子进程作为 Worker | 单机开发 / 希望 Web 与 Worker 进程隔离 | 避免热重载或多 Uvicorn worker 重复启动队列 Worker；要求设置 `LITESTAR_APP`，且不能使用进程内 `MemoryChannelsBackend`。 |
| **`"external"`**（生产推荐） | Web 进程**不启动** Worker，通过独立进程/容器运行 `app queues run` | Docker / Kubernetes / Railway 等生产环境 | **Web 与 Worker 彻底解耦**，可分别独立扩缩容、独立重启、互不影响响应延迟。 |

### 2.3 基于 PostgreSQL + Advanced Alchemy 的存储设计

`litestar-queues[advanced-alchemy]` 在数据库中维护 4 张表（本项目在 `src/app/db/models/_queues.py` 中将其绑定到共享的 SQLAlchemy metadata，并纳入 Alembic 迁移）：

1. **`queue_task`（`QueueTask`）**：核心任务表。保存任务 ID、任务名、所属队列、状态（`pending` / `scheduled` / `running` / `completed` / `failed` / `cancelled` / `expired`）、优先级、参数、重试次数、心跳时间（`heartbeat_at`）、执行结果、错误信息、自定义 `metadata_json` 等。
2. **`queue_task_reservation`（`QueueTaskReservation`）**：唯一性/去重预留表。配合 `@task(..., unique_by="arguments")` 或 `unique_by="task"`，防止同一任务被重复入队。
3. **`queue_task_event_history`（`QueueEventHistory`）**：持久化事件历史表。记录任务状态变更、进度更新、任务内 `context.log()` 输出，便于审计和前端断线重连后补拉历史。
4. **`queue_maintenance`（`QueueMaintenance`）**：维护任务协调表。用于多实例部署时通过数据库锁保证同一时间只有一个维护例程在执行，避免重复扫描。

> **为什么 PostgreSQL 也能做到低延迟？**
> 在 `SQLAlchemyBackendConfig(worker_wakeups=True)` 开启后（本项目在检测到 PostgreSQL 时自动开启，SQLite 自动关闭），任务入队时会通过 PostgreSQL `NOTIFY` 立即唤醒空闲 Worker，Worker 使用 `SELECT ... FOR UPDATE SKIP LOCKED` 原子抢占任务，既不需要轮询空转，也不会出现多个 Worker 重复消费同一条任务。

---

## 3. 在 Litestar 中的架构与配置实战（结合本项目）

### 3.1 整体协作流程

```mermaid
flowchart LR
    Client["客户端 / HTTP 请求"] --> Controller["Litestar Controller<br/>注入 QueueService"]
    Controller -- "queue_service.enqueue()" --> PG[("PostgreSQL<br/>queue_task / NOTIFY")]
    PG -- "LISTEN 唤醒 +<br/>SKIP LOCKED 抢占" --> Worker["Queue Worker<br/>(asgi / server / external)"]
    Worker -- "执行 @task 函数<br/>progress() / log()" --> Publisher["QueueEventPublisher"]
    Publisher -- "持久化历史" --> History[("queue_task_event_history")]
    Publisher -- "实时发布" --> Channels["ChannelsPlugin<br/>(Memory / Redis)"]
    Channels -- "SSE / WebSocket<br/>/api/queues/events" --> Client
```

### 3.2 本项目的 6 步集成链路

#### 第 1 步：绑定 ORM 模型与迁移

在 `src/app/db/models/_queues.py` 中引入 `litestar-queues` 提供的 4 个 ORM 模型并在 `src/app/db/models/__init__.py` 导出，使其共享应用的 `UUIDAuditBase` / Advanced Alchemy metadata，从而自动被 Alembic 识别并生成建表迁移脚本。

#### 第 2 步：构建 `QueueConfig`

在 `src/app/lib/settings.py` 的 `QueueSettings.get_config()` 中组装完整的 `QueueConfig`，再于 `src/app/config.py` 中实例化为模块级单例 `config.queues`：

- **`queue_backend`**：`SQLAlchemyBackendConfig`，复用 `config.alchemy`（与业务共享数据库连接配置），指定 4 个模型类，并按数据库方言决定是否开启 `worker_wakeups`。
- **`execution_backend`**：默认 `"local"`。
- **`worker`**：配置 `placement`、并发度 `max_concurrency`、单批领取数 `batch_size`、轮询间隔 `poll_interval`、监听的队列列表 `queues=("default", "emails", "reports", "maintenance")`、心跳间隔 `30s`、优雅停机超时 `60s`。
- **`maintenance`**：配置僵死任务判定时间（`stale_after=900` 秒）、清理预算（`time_budget=300` 秒）与保留时长（`terminal_retention`）。
- **`observability`**：按需接入 OpenTelemetry、Prometheus 指标与 SQLCommenter。
- **`events`**：配置实时交付（`EventDeliveryConfig`）、SSE/WebSocket 鉴权流端点（`EventStreamConfig`，路径 `/api/queues/events`，含登录守卫与按任务发起人/超级管理员过滤的 `channel_authorizer`）以及历史写入（`EventHistoryConfig`）。
- **`scheduler_canary_task`**：指定心跳探针任务 `"system.scheduler_canary"`，供运维监控定时调度器是否存活。
- **`error_sanitizer`**：对写入任务记录的异常信息脱敏，避免把敏感堆栈暴露给前端。

#### 第 3 步：注册插件与自动发现任务

在 `src/app/server/plugins.py` 中：

- 注册 `QueuePlugin(config=config.queues)`：
  - 注册 `queue_service` 依赖注入与 `QueueService` 签名命名空间；
  - 挂载 `/api/queues/events` 实时流路由（当启用 `EventStreamConfig` 时）；
  - 注册 Litestar CLI 的 `queues` 子命令组；
  - 挂载 `_lifespan`（负责打开/关闭 `QueueService`、初始化定时任务、在 `placement="asgi"` 时启停内置 Worker）。
- 注册 `AutowirePlugin(config=AutowireConfig(domain_packages=["app.domain"], integrations=["queues"], ...))`：
  - `litestar-autowire[queues]` 会自动扫描 `app.domain` 下各领域模块的 `jobs/` 包，完成 `@task` 函数的导入与注册，无需手动在 `QueueConfig.task_modules` 中逐个列举。

#### 第 4 步：编写任务（`@task`）

本项目中存在三类典型任务写法：

1. **普通异步任务（带指数退避重试与参数去重）**——见 `src/app/domain/accounts/jobs/_email.py`：
   ```python
   _EMAIL_RETRY = RetryBackoff(initial_delay=2.0, multiplier=2.0, max_delay=120.0)

   @task(
       "email.send_verification",
       queue="emails",
       retries=3,
       retry_backoff=_EMAIL_RETRY,
       unique_by="arguments",
   )
   async def send_verification_email_task(email: str, token: str, ...) -> bool:
       context = get_current_task_context()
       if context is not None:
           await context.log("Sending verification email")
       ...
   ```

2. **带进度上报与不可重试错误的耗时任务**——见 `src/app/domain/system/jobs/_report.py`：
   ```python
   @task(
       "reports.export_team_summary",
       queue="reports",
       retries=3,
       retry_backoff=RetryBackoff(initial_delay=2.0, multiplier=2.0, max_delay=60.0),
       unique_by="arguments",
   )
   async def export_team_summary(team_id: str, requested_by_id: str) -> dict[str, Any]:
       context = get_current_task_context()
       if context is not None:
           await context.progress(current=1, total=3, message="Loading team record")
       # 数据不存在等业务错误，直接抛出 NonRetryableError 避免无意义重试
       if team is None:
           raise NonRetryableError("Team not found")
       ...
   ```

3. **周期性定时任务（Cron）**——见 `src/app/domain/system/jobs/_maintenance.py` 和 `src/app/domain/accounts/jobs/_oauth_refresh.py`：
   ```python
   @task(
       "system.cleanup_auth_tokens",
       queue="maintenance",
       cron="0 * * * *",  # 每小时整点执行
       retries=3,
       unique_by="task",  # 同一时刻只保留一个实例
   )
   async def cleanup_auth_tokens() -> dict[str, int]:
       ...
   ```

#### 第 5 步：在 Controller 中入队与管理任务

通过 `NamedDependency[QueueService]` 注入 `queue_service`（见 `src/app/domain/system/controllers/_queue.py` 和 `src/app/domain/admin/controllers/_queue.py`）：

```python
# 入队任务（可附带 metadata 用于归属校验和检索）
report_task = await queue_service.enqueue(
    export_team_summary,
    team_id=str(team_id),
    requested_by_id=str(current_user.id),
    metadata={"requested_by_id": str(current_user.id), "team_id": str(team_id)},
)

# 分页查询任务
page = await queue_service.list_tasks(queue="reports", status="running", limit=50, offset=0)

# 查询单个任务
task_record = await queue_service.get_task(task_id)

# 取消排队中或运行中的任务
cancelled = await queue_service.cancel_task(task_id, include_running=True)
```

#### 第 6 步：CLI 运维与独立 Worker 部署

`QueuePlugin` 向应用 CLI 注入了 `queues` 命令组（本项目入口为 `uv run app queues ...`）：

| 命令 | 用途 |
| --- | --- |
| `uv run app queues run` | 启动独立 Worker 进程（生产环境配合 `QUEUES_PLACEMENT=external` 使用，见 `deploy/docker/Dockerfile.worker`）。 |
| `uv run app queues status` | 查看各队列与各状态的任务数量（支持 `--json`）。 |
| `uv run app queues scheduler-health` | 检查 `scheduler_canary` 心跳任务最近是否正常执行，用于健康探针与告警。 |
| `uv run app queues run-maintenance --json` | 执行一次队列维护（回收僵死任务、清理终态历史等），适合接入 Kubernetes CronJob 或 Railway Cron。 |
| `uv run app queues run-task <task_name>` | 手动触发执行指定任务，便于排查或补跑。 |
| `uv run app queues run-consumer` | 当使用外部消息队列执行后端（如 Kafka / RabbitMQ / SQS）时启动持续消费者。 |

---

## 4. 环境变量配置速查

本项目通过 `src/app/lib/settings.py` 的 `QueueSettings` 暴露了以下环境变量：

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `QUEUES_PLACEMENT` | `asgi` | Worker 部署模式：`asgi`、`server`、`external`。生产独立容器部署应设为 `external`。 |
| `QUEUES_EXECUTION_BACKEND` | `local` | 执行后端：`local`（Worker 异步执行）、`immediate`（测试用同步执行）等。 |
| `QUEUES_MAX_CONCURRENCY` | `8` | 单个 Worker 进程内的最大并发协程数。 |
| `QUEUES_BATCH_SIZE` | `10` | 每次从数据库批量领取的任务上限。 |
| `QUEUES_POLL_INTERVAL` | `0.25` | 无 `NOTIFY` 唤醒时的兜底轮询间隔（秒）。 |
| `QUEUES_NAMES` | `default,emails,reports,maintenance` | 当前 Worker 监听的队列名称列表。可为不同 Worker 容器分配不同子集实现资源隔离。 |
| `QUEUES_STREAM_ENABLED` | `true` | 是否挂载实时事件流端点（SSE / WebSocket）。 |
| `QUEUES_STREAM_PATH` | `/api/queues/events` | 实时事件流挂载路径。 |
| `QUEUES_TERMINAL_RETENTION_SECONDS` | `None` | 已完成/失败/取消等终态任务的保留秒数；不设则默认长期保留。 |
| `QUEUES_ENABLE_PROMETHEUS` | `false` | 是否暴露队列 Prometheus 指标。 |
| `QUEUES_WORKER_WAKEUPS` | 自动（PG 为 `true`，SQLite 为 `false`） | 是否启用 PostgreSQL `LISTEN/NOTIFY` 低延迟唤醒。 |

---

## 5. 应用场景与最佳实践

### 5.1 典型应用场景

1. **请求解耦与第三方 I/O 异步化**
   - 如本项目的验证邮件、密码重置邮件、欢迎邮件、团队邀请邮件（`emails` 队列）。
   - HTTP 接口只需将任务写入数据库即可快速返回，避免 SMTP / 外部 API 抖动拖慢接口响应；配合 `retries=3` + `RetryBackoff` 自动应对临时网络故障。
2. **耗时计算与实时进度反馈**
   - 如本项目的团队汇总报表导出（`reports` 队列），或文件转码、批量导入导出、AI 推理任务。
   - 任务中调用 `context.progress(current, total, message)`，前端通过 `/api/queues/events` 的 SSE 或 WebSocket 实时渲染进度条，而无需高频轮询接口。
3. **周期性定时任务（替代独立 Cron / Celery Beat）**
   - 如本项目的 `system.cleanup_auth_tokens`（每小时清理过期令牌、会话和限流记录）、`accounts.refresh_oauth_tokens`（每 15 分钟刷新即将过期的 OAuth Token）、`system.scheduler_canary`（每 5 分钟调度器心跳）。
   - 定时逻辑随应用代码一起版本化管理，且支持 `unique_by="task"` 防止重入。
4. **AI / MCP 工具的异步长任务触发**
   - 如本项目中 `UserQueueController.enqueue_team_report` 同时暴露为 MCP Tool（`enqueue_team_report` / `list_my_tasks`），让外部 Agent 安全地触发后台任务并查询执行结果。

### 5.2 开发与生产最佳实践

- **合理拆分队列**：像本项目一样将 `emails`（高优先级、短耗时）、`reports`（中低优先级、长耗时）、`maintenance`（周期后台任务）分开；生产环境甚至可以启动多组 Worker 容器，分别只监听特定队列。
- **区分可重试与不可重试错误**：网络超时、限流、短暂数据库抖动直接抛出异常交由 `RetryBackoff` 重试；参数非法、目标记录不存在等确定性错误应抛出 `NonRetryableError`，立即失败，不浪费重试配额。
- **任务参数保持可序列化且轻量**：尽量传 ID（如 `team_id: str`）而非整块 ORM 对象，在任务执行时重新从数据库读取最新数据；同时注意不要长时间占着数据库事务去请求外部 HTTP 接口（参考 `src/app/domain/accounts/jobs/_oauth_refresh.py` 的短事务拆分做法）。
- **开启幂等去重**：对邮件发送、报表生成、定时维护任务合理配置 `unique_by="arguments"` 或 `unique_by="task"`，防止重复点击或重试造成重复副作用。
- **生产部署 Checklist**：
  1. Web 容器与 Worker 容器分离：Web 与 Worker 均设置 `QUEUES_PLACEMENT=external`，Worker 容器运行 `app queues run`。
  2. 若需要跨进程实时事件流（SSE / WebSocket），将 `ChannelsPlugin` 后端从 `MemoryChannelsBackend` 切换为 Redis 等跨进程后端，并确保 `ChannelsPlugin` 注册在 `QueuePlugin` 之前且开启 `arbitrary_channels_allowed=True`。
  3. 配置定时 Cron 执行 `app queues run-maintenance --json`（回收僵死任务与过期数据），并监控 `app queues scheduler-health`。
