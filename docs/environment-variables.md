# `.env.local.example` 环境变量说明

本文逐项说明项目根目录 `.env.local.example` 中的环境变量。

该模板包含：

- **41 个启用变量**
- **3 个注释形式的可选变量**
- 共 **44 个环境变量**

本地初始化：

```powershell
Copy-Item .env.local.example .env
```

或：

```bash
cp .env.local.example .env
```

---

## 1. 环境变量加载规则

应用通过：

```python
Settings.from_env()
```

加载当前工作目录下的 `.env`：

```python
env_file = Path(f"{os.curdir}/.env")
if env_file.is_file():
    load_dotenv(env_file, override=False)
```

需要注意：

1. 默认只读取**当前工作目录**下的 `.env`。
2. 建议从项目根目录启动应用。
3. `override=False` 表示系统环境变量优先。
4. 生产环境应由平台环境变量或 Secret Manager 注入配置。
5. `get_settings()` 有缓存，修改变量后需要重启进程。
6. `.env` 已被 `.gitignore` 忽略，不要提交真实密钥。

优先级：

```text
系统/平台环境变量
  > .env 文件
  > 代码默认值
```

---

# 2. 应用基础配置

| 变量 | 模板值 | 是否必需 | 说明 |
| --- | --- | --- | --- |
| `SECRET_KEY` | `your-32-byte-or-longer-secret-key-here` | 是 | 应用安全密钥，用于认证、CSRF 和安全派生密钥 |
| `LITESTAR_DEBUG` | `true` | 否 | Litestar 调试模式 |
| `LITESTAR_HOST` | `0.0.0.0` | 否 | ASGI 服务监听地址 |
| `LITESTAR_PORT` | `8000` | 否 | ASGI 服务监听端口 |
| `APP_URL` | `http://localhost:8000` | 是 | 应用公开 URL，用于 OAuth 回调、邀请链接等 |
| `LOG_LEVEL` | `20` | 否 | 日志级别，使用 Python logging 数字级别 |

## 2.1 `SECRET_KEY`

```dotenv
SECRET_KEY='your-32-byte-or-longer-secret-key-here'
```

作用：

- 安全相关密钥派生
- CSRF 保护
- 认证和加密辅助
- 生产环境必须使用稳定且高强度的随机值

本地示例值必须替换。生产环境建议生成一次并保存到 Secret Manager：

```bash
openssl rand -base64 48
```

不要在生产环境依赖代码中的随机默认值，否则进程重启后密钥可能变化。

## 2.2 `LITESTAR_DEBUG`

```dotenv
LITESTAR_DEBUG=true
```

本地开发建议：

```text
true
```

生产环境必须：

```text
false
```

调试模式可能暴露更多错误细节，不应在生产环境开启。

## 2.3 `LITESTAR_HOST`

```dotenv
LITESTAR_HOST=0.0.0.0
```

作用：

```text
0.0.0.0       监听所有网卡，Docker/容器常用
127.0.0.1     只监听本机
```

## 2.4 `LITESTAR_PORT`

```dotenv
LITESTAR_PORT=8000
```

ASGI 服务实际监听端口。

注意不要和 `APP_URL` 混淆：

```text
LITESTAR_PORT  服务监听端口
APP_URL        浏览器/外部系统访问应用的公开 URL
```

## 2.5 `APP_URL`

```dotenv
APP_URL=http://localhost:8000
```

用于生成外部访问地址，例如：

- OAuth 回调地址
- 邮件中的邀请链接
- 对外展示的应用地址

生产示例：

```dotenv
APP_URL=https://app.example.com
```

## 2.6 `LOG_LEVEL`

```dotenv
LOG_LEVEL=20
```

Python logging 常用数字级别：

```text
10  DEBUG
20  INFO
30  WARNING
40  ERROR
50  CRITICAL
```

本地通常使用 `20`，生产可按需要调整为 `20` 或 `30`。

---

# 3. 数据库配置

| 变量 | 模板值 | 说明 |
| --- | --- | --- |
| `DATABASE_ECHO` | `false` | 是否输出 SQLAlchemy SQL 日志 |
| `DATABASE_ECHO_POOL` | `false` | 是否输出连接池日志 |
| `DATABASE_POOL_DISABLED` | `false` | 是否禁用连接池并使用 `NullPool` |
| `DATABASE_MAX_POOL_OVERFLOW` | `10` | 连接池允许的额外连接数 |
| `DATABASE_POOL_SIZE` | `5` | 连接池基础连接数 |
| `DATABASE_POOL_TIMEOUT` | `30` | 等待连接池连接的超时时间，单位秒 |
| `DATABASE_USER` | `app` | 数据库用户名，用于拼接 URL |
| `DATABASE_PASSWORD` | `app` | 数据库密码，用于拼接 URL |
| `DATABASE_HOST` | `localhost` | 数据库主机，用于拼接 URL |
| `DATABASE_PORT` | `15432` | 数据库端口，用于拼接 URL |
| `DATABASE_DB` | `app` | 数据库名称，用于拼接 URL |
| `DATABASE_URL` | 由前面变量拼接 | 应用真正使用的数据库连接 URL |

## 3.1 `DATABASE_ECHO`

```dotenv
DATABASE_ECHO=false
```

设为 `true` 后，SQLAlchemy 会输出执行的 SQL。

适合本地调试，不适合生产长期开启。

## 3.2 `DATABASE_ECHO_POOL`

```dotenv
DATABASE_ECHO_POOL=false
```

输出连接池的获取、归还和连接生命周期日志。

适合排查连接池问题。

## 3.3 `DATABASE_POOL_DISABLED`

```dotenv
DATABASE_POOL_DISABLED=false
```

为 `true` 时使用 SQLAlchemy `NullPool`：

- 每次请求创建连接
- 使用后立即关闭
- 不使用应用侧连接池

适合：

- Serverless
- 外部 PgBouncer
- 不希望应用维护连接池的场景

## 3.4 `DATABASE_MAX_POOL_OVERFLOW`

```dotenv
DATABASE_MAX_POOL_OVERFLOW=10
```

当连接池基础连接耗尽后，允许额外创建的临时连接数量。

示例：

```text
DATABASE_POOL_SIZE=5
DATABASE_MAX_POOL_OVERFLOW=10
最大并发连接数约 = 15
```

## 3.5 `DATABASE_POOL_SIZE`

```dotenv
DATABASE_POOL_SIZE=5
```

连接池保持的基础连接数量。

需要根据：

- PostgreSQL 最大连接数
- API 实例数
- Worker 实例数
- PgBouncer 配置

综合调整。

## 3.6 `DATABASE_POOL_TIMEOUT`

```dotenv
DATABASE_POOL_TIMEOUT=30
```

从连接池等待可用连接的最长时间，单位秒。

超时后会抛出数据库连接池异常。

## 3.7 `DATABASE_USER` 到 `DATABASE_DB`

```dotenv
DATABASE_USER=app
DATABASE_PASSWORD=app
DATABASE_HOST=localhost
DATABASE_PORT=15432
DATABASE_DB=app
```

这些变量本身不是 `DatabaseSettings` 直接读取的字段。

它们主要用于在 `.env` 中拼接：

```dotenv
DATABASE_URL=postgresql+asyncpg://${DATABASE_USER}:${DATABASE_PASSWORD}@${DATABASE_HOST}:${DATABASE_PORT}/${DATABASE_DB}
```

应用真正读取的是 `DATABASE_URL`。

如果平台直接提供完整 `DATABASE_URL`，通常不需要设置这些拆分变量。

## 3.8 `DATABASE_URL`

```dotenv
DATABASE_URL=postgresql+asyncpg://${DATABASE_USER}:${DATABASE_PASSWORD}@${DATABASE_HOST}:${DATABASE_PORT}/${DATABASE_DB}
```

这是应用实际使用的数据库连接字符串。

本地展开后类似：

```text
postgresql+asyncpg://app:app@localhost:15432/app
```

设计特点：

- 使用 `asyncpg` 异步驱动
- 支持 `postgres://` 和 `postgresql://` 自动规范化为 `postgresql+asyncpg://`
- 密码包含特殊字符时需要 URL 编码

生产环境示例：

```dotenv
DATABASE_URL=postgresql+asyncpg://app:password@db.internal:5432/app
```

---

# 4. PostgreSQL 队列配置

| 变量 | 模板值 | 说明 |
| --- | --- | --- |
| `QUEUES_MAX_CONCURRENCY` | `10` | Worker 最大并发任务数 |
| `QUEUES_POLL_INTERVAL` | `1.0` | 没有任务时的轮询间隔，单位秒 |
| `QUEUES_PLACEMENT` | `asgi` | Worker 的部署位置 |

## 4.1 `QUEUES_MAX_CONCURRENCY`

```dotenv
QUEUES_MAX_CONCURRENCY=10
```

同一个 Worker 最多同时执行多少个任务。

需要考虑：

- CPU/内存
- 数据库连接数
- 任务类型
- 是否需要限制单个队列的并发

## 4.2 `QUEUES_POLL_INTERVAL`

```dotenv
QUEUES_POLL_INTERVAL=1.0
```

Worker 没有任务时的基础轮询间隔，单位秒。

队列同时使用 PostgreSQL `LISTEN/NOTIFY` 唤醒，因此通常不需要非常短的轮询间隔。

## 4.3 `QUEUES_PLACEMENT`

```dotenv
QUEUES_PLACEMENT=asgi
```

可选模式：

```text
asgi      每个 ASGI 进程内运行一个 Worker
server    Litestar CLI 服务进程管理 Worker 子进程
external  由独立命令 app queues run 运行 Worker
```

含义：

- `asgi`：开发方便，但 Worker 数量与 Web 进程数量相乘
- `server`：由 Litestar CLI 服务生命周期管理
- `external`：生产环境独立 Worker 容器/进程，推荐横向扩展时使用

---

# 5. 前端与 Vite 配置

| 变量 | 模板值 | 说明 |
| --- | --- | --- |
| `VITE_DEV_MODE` | `true` | 是否启用 Vite 开发服务器模式 |
| `VITE_PORT` | `3006` | Vite 开发服务器端口 |
| `ALLOWED_CORS_ORIGINS` | `["http://localhost:3006","http://localhost:8000"]` | 允许跨域访问 API 的前端来源 |

## 5.1 `VITE_DEV_MODE`

```dotenv
VITE_DEV_MODE=true
```

本地开发：

```text
true   启用 Vite 开发服务器、HMR 和前端开发体验
false  使用构建后的静态资源
```

生产环境通常：

```dotenv
VITE_DEV_MODE=false
```

如果前端迁移到 Cloudflare Workers + Rsbuild，后端不再托管 SPA，这个变量可以删除。

## 5.2 `VITE_PORT`

```dotenv
VITE_PORT=3006
```

Vite 开发服务器监听端口。

本地前后端开发时通常：

```text
后端：http://localhost:8000
前端：http://localhost:3006
```

## 5.3 `ALLOWED_CORS_ORIGINS`

```dotenv
ALLOWED_CORS_ORIGINS=["http://localhost:3006","http://localhost:8000"]
```

允许访问后端 API 的前端来源。

代码支持：

- JSON 数组形式
- 逗号分隔形式

例如：

```dotenv
ALLOWED_CORS_ORIGINS=https://app.example.com,https://admin.example.com
```

当前 CORS 配置启用了：

```python
allow_credentials=True
```

因此生产环境必须设置精确来源，不能使用：

```dotenv
ALLOWED_CORS_ORIGINS=*
```

否则会带来严重安全和浏览器兼容问题。

---

# 6. 反向代理配置

| 变量 | 模板值 | 状态 | 说明 |
| --- | --- | --- | --- |
| `LITESTAR_TRUSTED_PROXIES` | `*` | 注释，可选 | 信任哪些反向代理传来的 `X-Forwarded-*` 头 |

## 6.1 `LITESTAR_TRUSTED_PROXIES`

```dotenv
# LITESTAR_TRUSTED_PROXIES=*
```

用于正确识别：

- HTTPS
- 客户端 IP
- `X-Forwarded-For`
- `X-Forwarded-Proto`
- OAuth 回调协议

当前代码中：

```text
*
```

不会信任所有公网 IP，而是展开为：

- loopback
- private
- shared
- link-local

代理网络。

生产环境更推荐配置明确 CIDR：

```dotenv
LITESTAR_TRUSTED_PROXIES=10.0.0.0/8,172.16.0.0/12,192.168.0.0/16
```

---

# 7. 邮件配置

| 变量 | 模板值 | 说明 |
| --- | --- | --- |
| `EMAIL_BACKEND` | `smtp` | 邮件后端类型 |
| `EMAIL_SMTP_HOST` | `localhost` | SMTP 主机 |
| `EMAIL_SMTP_PORT` | `11025` | SMTP 端口 |
| `EMAIL_SMTP_USER` | 空 | SMTP 用户名 |
| `EMAIL_SMTP_PASSWORD` | 空 | SMTP 密码 |
| `EMAIL_USE_TLS` | `false` | 是否使用 STARTTLS |
| `EMAIL_USE_SSL` | `false` | 是否使用隐式 SSL |
| `EMAIL_FROM_ADDRESS` | `noreply@localhost` | 发件邮箱 |
| `EMAIL_FROM_NAME` | `"Litestar Dev App"` | 发件人名称 |
| `EMAIL_TIMEOUT` | `30` | SMTP 超时时间，单位秒 |

## 7.1 `EMAIL_BACKEND`

```dotenv
EMAIL_BACKEND=smtp
```

代码支持的常见值：

```text
console  控制台输出，不真正发送
smtp     SMTP 服务器
resend   Resend API
```

本地模板使用 SMTP + Mailpit。

生产可使用：

```dotenv
EMAIL_BACKEND=resend
RESEND_API_KEY=re_xxxxxxxxx
```

或：

```dotenv
EMAIL_BACKEND=smtp
```

## 7.2 `EMAIL_SMTP_HOST`

```dotenv
EMAIL_SMTP_HOST=localhost
```

本地 Mailpit：

```text
localhost
```

生产示例：

```dotenv
EMAIL_SMTP_HOST=smtp.example.com
```

## 7.3 `EMAIL_SMTP_PORT`

```dotenv
EMAIL_SMTP_PORT=11025
```

本地 Mailpit 使用 `11025`。

常见生产端口：

```text
587  STARTTLS
465  SSL/TLS
25   传统 SMTP
```

## 7.4 `EMAIL_SMTP_USER` 与 `EMAIL_SMTP_PASSWORD`

```dotenv
EMAIL_SMTP_USER=
EMAIL_SMTP_PASSWORD=
```

本地 Mailpit 通常不需要认证，因此为空。

生产环境通常必须设置，并放入 Secret Manager。

## 7.5 `EMAIL_USE_TLS`

```dotenv
EMAIL_USE_TLS=false
```

表示是否使用 STARTTLS，通常配合端口 `587`。

## 7.6 `EMAIL_USE_SSL`

```dotenv
EMAIL_USE_SSL=false
```

表示是否使用隐式 SSL/TLS，通常配合端口 `465`。

不要随意同时开启 `EMAIL_USE_TLS` 和 `EMAIL_USE_SSL`，应按邮件服务商要求选择一种。

## 7.7 `EMAIL_FROM_ADDRESS`

```dotenv
EMAIL_FROM_ADDRESS=noreply@localhost
```

发件邮箱地址。

生产环境必须使用已验证的发件域名，例如：

```dotenv
EMAIL_FROM_ADDRESS=noreply@example.com
```

## 7.8 `EMAIL_FROM_NAME`

```dotenv
EMAIL_FROM_NAME="Litestar Dev App"
```

邮件客户端显示的发送人名称。

有空格时需要引号。

## 7.9 `EMAIL_TIMEOUT`

```dotenv
EMAIL_TIMEOUT=30
```

SMTP 操作超时时间，单位秒。

---

# 8. GitHub OAuth 配置

以下变量在模板中是注释状态，属于可选配置。

| 变量 | 模板值 | 状态 | 说明 |
| --- | --- | --- | --- |
| `GITHUB_OAUTH2_CLIENT_ID` | 空 | 注释 | GitHub OAuth Client ID |
| `GITHUB_OAUTH2_CLIENT_SECRET` | 空 | 注释 | GitHub OAuth Client Secret |

## 8.1 `GITHUB_OAUTH2_CLIENT_ID`

```dotenv
# GITHUB_OAUTH2_CLIENT_ID=
```

GitHub OAuth App 的 Client ID。

## 8.2 `GITHUB_OAUTH2_CLIENT_SECRET`

```dotenv
# GITHUB_OAUTH2_CLIENT_SECRET=
```

GitHub OAuth App 的 Client Secret。

只有两个变量同时存在时，GitHub OAuth 才会启用。

本地回调地址：

```text
http://localhost:8000/api/auth/oauth/github/callback
```

生产回调示例：

```text
https://api.example.com/api/auth/oauth/github/callback
```

生产环境 Client Secret 必须保存在 Secret Manager 中。

---

# 9. S3 对象存储配置

| 变量 | 模板值 | 说明 |
| --- | --- | --- |
| `STORAGE_S3_ENDPOINT` | `http://localhost:19000` | S3 兼容服务 Endpoint |
| `STORAGE_S3_ACCESS_KEY` | `app` | S3 Access Key |
| `STORAGE_S3_SECRET_KEY` | `app` | S3 Secret Key |
| `STORAGE_S3_BUCKET` | `uploads` | 存储桶名称 |
| `STORAGE_S3_REGION` | `us-east-1` | S3 区域 |
| `STORAGE_S3_ALLOW_HTTP` | `true` | 是否允许 HTTP |
| `STORAGE_S3_VIRTUAL_HOSTED_STYLE` | `false` | 是否使用虚拟主机风格地址 |

## 9.1 启用条件

只有以下四个变量全部设置时，头像上传才会启用：

```text
STORAGE_S3_ENDPOINT
STORAGE_S3_ACCESS_KEY
STORAGE_S3_SECRET_KEY
STORAGE_S3_BUCKET
```

缺任意一个，对象存储功能保持关闭。

## 9.2 `STORAGE_S3_ENDPOINT`

```dotenv
STORAGE_S3_ENDPOINT=http://localhost:19000
```

本地 RustFS：

```text
http://localhost:19000
```

生产示例：

```dotenv
STORAGE_S3_ENDPOINT=https://s3.us-east-1.amazonaws.com
```

或 Railway Bucket Endpoint。

## 9.3 `STORAGE_S3_ACCESS_KEY`

```dotenv
STORAGE_S3_ACCESS_KEY=app
```

S3 Access Key。

生产环境应使用独立 IAM 凭证，并限制到指定 Bucket。

## 9.4 `STORAGE_S3_SECRET_KEY`

```dotenv
STORAGE_S3_SECRET_KEY=app
```

S3 Secret Key。

生产环境必须放入 Secret Manager，不能提交到 Git。

## 9.5 `STORAGE_S3_BUCKET`

```dotenv
STORAGE_S3_BUCKET=uploads
```

对象存储桶名称。

本地 `make start-infra` 会创建 `uploads` 桶。

生产环境必须提前创建对应 Bucket。

## 9.6 `STORAGE_S3_REGION`

```dotenv
STORAGE_S3_REGION=us-east-1
```

S3 区域。

Railway Bucket 通常使用：

```dotenv
STORAGE_S3_REGION=auto
```

AWS S3 使用实际区域，例如：

```dotenv
STORAGE_S3_REGION=ap-southeast-1
```

## 9.7 `STORAGE_S3_ALLOW_HTTP`

```dotenv
STORAGE_S3_ALLOW_HTTP=true
```

本地 RustFS 使用 HTTP，因此为 `true`。

生产环境应为：

```dotenv
STORAGE_S3_ALLOW_HTTP=false
```

强制使用 HTTPS。

## 9.8 `STORAGE_S3_VIRTUAL_HOSTED_STYLE`

```dotenv
STORAGE_S3_VIRTUAL_HOSTED_STYLE=false
```

控制 S3 请求地址风格。

本地 RustFS/MinIO：

```dotenv
STORAGE_S3_VIRTUAL_HOSTED_STYLE=false
```

地址风格：

```text
http://localhost:19000/uploads/...
```

Railway Bucket 等通常使用：

```dotenv
STORAGE_S3_VIRTUAL_HOSTED_STYLE=true
```

地址风格：

```text
https://<bucket>.<endpoint-host>/...
```

---

# 10. 本地基础设施端口

`.env.local.example` 对应以下本地服务：

| 服务 | 地址 |
| --- | --- |
| Litestar API | `http://localhost:8000` |
| Vite 开发服务器 | `http://localhost:3006` |
| PostgreSQL | `localhost:15432` |
| Mailpit Web UI | `http://localhost:18025` |
| Mailpit SMTP | `localhost:11025` |
| RustFS S3 API | `http://localhost:19000` |
| RustFS Console | `http://localhost:19001` |

---

# 11. 生产环境必须重点检查的变量

```dotenv
SECRET_KEY
LITESTAR_DEBUG=false
APP_URL
DATABASE_URL
DATABASE_ECHO=false
DATABASE_ECHO_POOL=false
QUEUES_PLACEMENT=external
VITE_DEV_MODE=false
ALLOWED_CORS_ORIGINS
LITESTAR_TRUSTED_PROXIES
EMAIL_BACKEND
EMAIL_SMTP_HOST
EMAIL_SMTP_PORT
EMAIL_SMTP_USER
EMAIL_SMTP_PASSWORD
EMAIL_FROM_ADDRESS
GITHUB_OAUTH2_CLIENT_ID
GITHUB_OAUTH2_CLIENT_SECRET
STORAGE_S3_ENDPOINT
STORAGE_S3_ACCESS_KEY
STORAGE_S3_SECRET_KEY
STORAGE_S3_BUCKET
STORAGE_S3_REGION
STORAGE_S3_ALLOW_HTTP=false
STORAGE_S3_VIRTUAL_HOSTED_STYLE
```

其中必须放入 Secret Manager 的包括：

```text
SECRET_KEY
DATABASE_URL
EMAIL_SMTP_PASSWORD
RESEND_API_KEY
GITHUB_OAUTH2_CLIENT_SECRET
STORAGE_S3_ACCESS_KEY
STORAGE_S3_SECRET_KEY
```

---

# 12. 本地模板未包含但生产应考虑的变量

以下变量不在 `.env.local.example` 中，但生产部署时通常需要设置：

| 变量 | 生产建议 |
| --- | --- |
| `COOKIE_SECURE` | `true` |
| `PASSKEY_RP_ID` | 真实主域名，例如 `example.com` |
| `PASSKEY_ORIGINS` | 真实前端 Origin，例如 `["https://app.example.com"]` |
| `REGISTRATION_REQUIRE_VERIFICATION` | 通常 `true` |
| `SESSION_MAX_AGE` | 按业务设置 |
| `MFA_ISSUER` | 产品名称 |
| `PASSKEY_RP_NAME` | 产品名称 |
| `QUEUES_TERMINAL_RETENTION_SECONDS` | 按任务保留策略设置 |
| `QUEUES_ENABLE_PROMETHEUS` | 需要监控时开启 |
| `QUEUES_LOG_LEVEL` | 队列日志级别 |
| `SQLALCHEMY_LOG_LEVEL` | SQLAlchemy 日志级别 |
| `ASGI_ACCESS_LOG_LEVEL` | ASGI 访问日志级别 |
| `ASGI_ERROR_LOG_LEVEL` | ASGI 错误日志级别 |

---

# 13. 总结

`.env.local.example` 的变量可以归为八组：

```text
应用基础配置
数据库配置
PostgreSQL 队列配置
前端与 Vite 配置
反向代理配置
邮件配置
GitHub OAuth 配置
S3 对象存储配置
```

最重要的原则：

1. `.env` 用于本地开发，不提交。
2. `.env.local.example` 只作为模板。
3. 生产环境使用平台环境变量或 Secret Manager。
4. 生产环境设置稳定 `SECRET_KEY`。
5. 生产环境设置 `LITESTAR_DEBUG=false`。
6. 生产环境精确配置 `ALLOWED_CORS_ORIGINS`。
7. 生产环境使用 HTTPS，关闭 `STORAGE_S3_ALLOW_HTTP`。
8. 所有密钥不得提交到 Git 或打进 Docker 镜像。
