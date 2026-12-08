# ORM 表设计说明

本文按**用途**分类说明 `src/py/app/db/models` 下的 SQLAlchemy ORM 表设计。

当前共包含：

- **24 个 ORM 映射类**
- **25 张数据库表**
- 其中 `team_tag` 是多对多关联表，不是 ORM 映射类
- 队列相关的 4 张表由 `litestar-queues` 提供，并在 `src/py/app/db/models/_queues.py` 中绑定到共享 metadata

## 按用途分类总览

| 用途分类 | ORM / Table | 数量 |
| --- | --- | --- |
| 账号与权限 | `User`、`Role`、`UserRole` | 3 |
| 登录会话与通用状态 | `UserSession`、`AppStore` | 2 |
| 一次性认证流程 | `PurposeToken`、`MFALoginChallenge`、`PasskeyChallenge`、`OAuthTransaction` | 4 |
| MFA 与高保障认证 | `UserMFAFactor`、`UserMFARecoveryCode`、`StepUpGrant` | 3 |
| 外部身份与机器凭证 | `UserOAuthAccount`、`UserPasskey`、`APIKey` | 3 |
| 团队协作与标签 | `Team`、`TeamMember`、`TeamInvitation`、`Tag`、`team_tag` | 4 个 ORM + 1 个关联表 |
| 审计 | `AuditLog` | 1 |
| 后台任务 | `QueueTask`、`QueueTaskReservation`、`QueueEventHistory`、`QueueMaintenance` | 4 |

---

# 1. 账号与权限

这一组负责用户主体、应用角色以及用户和角色之间的关系。

## 1.1 `User`

| 项目 | 值 |
| --- | --- |
| ORM 类 | `User` |
| 表名 | `user_account` |
| 文件 | `src/py/app/db/models/_user.py` |

### 用途

应用用户主账号，保存身份信息、登录状态、密码哈希、安全版本和用户资料。

### 主要字段

| 字段 | 类型或约束 | 设计用途 |
| --- | --- | --- |
| `email` | 唯一、索引 | 主登录标识 |
| `username` | 唯一、索引、可空 | 可选用户名 |
| `name` | 可空 | 展示名称 |
| `phone` | 可空 | 手机号 |
| `hashed_password` | 可空、deferred | Argon2 密码哈希，默认查询不加载 |
| `has_password` | 数据库计算属性 | 不加载密码哈希即可判断是否设置密码 |
| `avatar` | `FileObject` | 头像元数据；文件内容存对象存储 |
| `is_active` | 布尔 | 账号是否可用 |
| `is_superuser` | 布尔 | 是否超级管理员 |
| `is_verified` | 布尔 | 邮箱是否已验证 |
| `security_epoch` | 整数 | 安全版本；修改密码后可批量失效旧会话 |
| `verified_at` | 日期 | 验证时间 |
| `joined_at` | 日期 | 注册日期 |
| `login_count` | 整数 | 登录次数 |
| `password_reset_at` | 时间 | 最近密码重置时间 |
| `failed_reset_attempts` | 整数 | 密码重置失败次数 |
| `reset_locked_until` | 时间 | 密码重置锁定截止时间 |

### 关系

```text
User.sessions        -> UserSession
User.roles           -> UserRole
User.teams           -> TeamMember
User.oauth_accounts  -> UserOAuthAccount
User.mfa_factors     -> UserMFAFactor
User.passkeys        -> UserPasskey
User.api_keys        -> APIKey
```

### 设计要点

- `email` 唯一，作为主要账号标识。
- `username` 唯一但可空，允许只使用邮箱登录。
- `hashed_password` 使用 deferred loading，避免普通用户查询时加载敏感哈希。
- `security_epoch` 是会话和认证授权失效的核心版本号。
- 用户删除时，其会话、凭证和关联记录通常级联删除。
- 头像采用“数据库元数据 + 对象存储内容”的混合存储方式。

## 1.2 `Role`

| 项目 | 值 |
| --- | --- |
| ORM 类 | `Role` |
| 表名 | `role` |
| 文件 | `src/py/app/db/models/_role.py` |

### 用途

应用级角色，例如 `superuser`、默认访问角色等。

### 主要字段

| 字段 | 设计用途 |
| --- | --- |
| `name` | 角色名称，唯一 |
| `description` | 角色描述 |
| `slug` | 稳定 URL/代码标识，由 `SlugKey` 提供 |

### 关系

```text
Role.users -> UserRole
```

### 设计要点

当前只有角色，没有 `permission` 表或 `role_permission` 表。权限判断主要通过角色和代码逻辑完成。

## 1.3 `UserRole`

| 项目 | 值 |
| --- | --- |
| ORM 类 | `UserRole` |
| 表名 | `user_account_role` |
| 文件 | `src/py/app/db/models/_user_role.py` |

### 用途

用户与角色之间的关联实体。

### 主要字段

| 字段 | 设计用途 |
| --- | --- |
| `user_id` | 外键到 `user_account.id`，级联删除 |
| `role_id` | 外键到 `role.id`，级联删除 |
| `assigned_at` | 角色分配时间 |

### 关系

```text
UserRole.user -> User
UserRole.role -> Role
```

### 关系模型

```text
User N─N Role
  通过 user_account_role
```

---

# 2. 登录会话与通用状态

这一组区分两类容易混淆的数据：

1. 已认证登录会话：`UserSession`
2. Litestar Server-Side Session 的 Cookie payload 以及通用临时状态：`AppStore`

## 2.1 `UserSession`

| 项目 | 值 |
| --- | --- |
| ORM 类 | `UserSession` |
| 表名 | `auth_session` |
| 文件 | `src/py/app/db/models/_security.py` |
| 服务 | `src/py/app/domain/accounts/services/_session.py` |

### 用途

服务端已认证浏览器会话记录，用于判断用户是否仍处于登录状态。

### 主要字段

| 字段 | 设计用途 |
| --- | --- |
| `session_id` | 登录会话 ID，唯一 |
| `binding_id` | 客户端绑定标识 |
| `binding_digest` | 客户端绑定摘要，唯一 |
| `user_id` | 所属用户，外键到 `user_account.id` |
| `security_epoch` | 会话签发时的用户安全版本 |
| `authenticated_at` | 完成认证时间 |
| `last_seen_at` | 最近访问时间 |
| `expires_at` | 过期时间 |
| `revoked_at` | 撤销时间 |
| `display_metadata` | 展示用元数据，例如设备信息 |

### 索引

```text
ix_auth_session_session_id          UNIQUE
ix_auth_session_binding_digest      UNIQUE
ix_auth_session_expires_at
ix_auth_session_user_expires        (user_id, expires_at)
```

### 关系

```text
User.sessions  -> list[UserSession]
UserSession.user -> User
```

### 设计要点

- 会话 ID 与绑定摘要都唯一，降低会话碰撞和劫持风险。
- `security_epoch` 与 `User.security_epoch` 配合，修改密码或执行安全操作后可使旧会话失效。
- 支持单个会话撤销，也支持某个用户全部会话撤销。
- `last_seen_at` 支持设备活跃状态和会话清理。
- `display_metadata` 用于保存设备、客户端等非关键展示信息，避免单独建设备表。

### 配套服务

`UserSessionService` 提供：

```text
start()
find_active()
find_active_with_user()
list_active_for_user()
mark_seen()
revoke()
revoke_for_user()
revoke_all_for_user()
```

## 2.2 `AppStore`

| 项目 | 值 |
| --- | --- |
| ORM 类 | `AppStore` |
| 表名 | `app_store` |
| 基类 | `StoreModelMixin` |

### 用途

Advanced Alchemy 通用 KV Store，用于保存可过期的临时状态。

### 主要字段

| 字段 | 设计用途 |
| --- | --- |
| `id` | 主键 |
| `key` | 逻辑键 |
| `namespace` | 逻辑命名空间 |
| `value` | 二进制值 |
| `expires_at` | 过期时间 |

### 唯一约束

```text
(key, namespace)
```

### 当前用途

```text
namespace="sessions"       Cookie Session 服务端 payload
namespace="login_methods"  登录方式记录
限流状态                     StoreRateLimiter
其他临时状态                通用 KV 数据
```

### 与 `auth_session` 的区别

```text
auth_session  -> 谁已经登录，会话是否合法
app_store     -> Cookie 对应的服务端 session payload
```

典型链路：

```text
浏览器 Cookie
  -> Litestar ServerSideSession
  -> SQLAlchemyStore(namespace="sessions")
  -> app_store

登录认证状态
  -> AccountStore
  -> UserSessionService
  -> auth_session
```

---

# 3. 一次性认证流程

这一组表用于短期、一次性、可消费的认证流程。共同目标是防止重放、暴力尝试和流程状态丢失。

## 3.1 `PurposeToken`

| 项目 | 值 |
| --- | --- |
| ORM 类 | `PurposeToken` |
| 表名 | `auth_purpose_token` |

### 用途

邮箱验证、密码重置、邀请等一次性目的令牌。

### 主要字段

| 字段 | 设计用途 |
| --- | --- |
| `token_id` | 令牌公开标识，唯一 |
| `token_hash` | 令牌摘要，唯一 |
| `purpose` | 令牌用途 |
| `user_id` | 可选用户外键 |
| `account_ref` | 账号引用 |
| `issued_security_epoch` | 签发时的安全版本 |
| `attempts` | 已尝试次数 |
| `maximum_attempts` | 最大尝试次数 |
| `expires_at` | 过期时间 |
| `consumed_at` | 消费时间 |
| `revoked_at` | 撤销时间 |

### 设计要点

- 不保存原始 token，只保存 `token_hash`。
- 支持限定最大尝试次数。
- 支持过期、消费和主动撤销。
- 可关联用户，也可只通过账号引用处理尚未落库的流程。

## 3.2 `MFALoginChallenge`

| 项目 | 值 |
| --- | --- |
| ORM 类 | `MFALoginChallenge` |
| 表名 | `auth_mfa_login_challenge` |

### 用途

密码验证成功后的 MFA 登录第二阶段挑战。

### 主要字段

| 字段 | 设计用途 |
| --- | --- |
| `challenge_hash` | 挑战摘要，唯一 |
| `user_id` | 所属用户 |
| `security_epoch` | 挑战签发时的安全版本 |
| `client_key` | 可选的客户端绑定键 |
| `issued_at` | 签发时间 |
| `expires_at` | 过期时间 |
| `consumed_at` | 消费时间 |

### 设计要点

- 一次性使用。
- 与 `security_epoch` 绑定，账号安全状态变化后挑战失效。
- 只保存 challenge hash，不保存可直接使用的挑战值。

## 3.3 `PasskeyChallenge`

| 项目 | 值 |
| --- | --- |
| ORM 类 | `PasskeyChallenge` |
| 表名 | `auth_passkey_challenge` |

### 用途

WebAuthn 注册或认证 ceremony 的短期挑战。

### 主要字段

| 字段 | 设计用途 |
| --- | --- |
| `challenge_id` | 挑战 ID，唯一 |
| `binding_digest` | 浏览器/会话绑定摘要 |
| `purpose` | 注册或认证用途 |
| `user_id` | 可选用户 |
| `rp_id` | WebAuthn Relying Party ID |
| `origins` | 允许的来源列表 |
| `user_verification` | 用户验证策略 |
| `algorithms` | 允许的算法列表 |
| `expires_at` | 过期时间 |
| `consumed_at` | 消费时间 |

### 设计要点

- 完整保存 WebAuthn ceremony 校验参数。
- 支持用户尚未登录时的认证挑战。
- 一次性消费，防止 challenge 重放。

## 3.4 `OAuthTransaction`

| 项目 | 值 |
| --- | --- |
| ORM 类 | `OAuthTransaction` |
| 表名 | `auth_oauth_transaction` |

### 用途

OAuth 登录、账号绑定、重新授权等流程的短期事务。

### 主要字段

| 字段 | 设计用途 |
| --- | --- |
| `state_hash` | OAuth state 摘要，唯一 |
| `binding_digest` | 浏览器/会话绑定摘要 |
| `operation` | 登录、绑定等操作类型 |
| `provider` | OAuth 提供方 |
| `expected_issuer` | 期望的 issuer |
| `redirect_uri` | 回调地址 |
| `return_to` | 完成后返回地址 |
| `requested_scopes` | 请求的 scopes |
| `protected_payload` | 加密后的 PKCE verifier、nonce 等 |
| `key_version` | 加密密钥版本 |
| `user_id` | 可选用户 |
| `session_binding` | 会话绑定值 |
| `security_epoch` | 安全版本 |
| `provider_account_id` | 外部账号标识 |
| `step_up_purpose` | step-up 用途 |
| `maximum_authentication_age` | 最大认证时长 |
| `expires_at` | 过期时间 |
| `consumed_at` | 消费时间 |

### 设计要点

- PKCE verifier、nonce 等敏感内容不直接落明文，放入 `protected_payload`。
- state 只保存摘要。
- 绑定浏览器会话和安全版本，防止 OAuth CSRF 与流程串用。
- 一次性消费。

---

# 4. MFA 与高保障认证

这一组保存长期或短期的高保障认证凭证。

## 4.1 `UserMFAFactor`

| 项目 | 值 |
| --- | --- |
| ORM 类 | `UserMFAFactor` |
| 表名 | `auth_mfa_factor` |

### 用途

用户已注册或正在注册的 TOTP MFA 因子。

### 主要字段

| 字段 | 设计用途 |
| --- | --- |
| `method_id` | 认证方式 ID，唯一 |
| `enrollment_id` | 注册流程 ID，唯一、可空 |
| `user_id` | 所属用户 |
| `kind` | 因子类型，默认 `totp` |
| `secret_ciphertext` | 加密后的 TOTP secret |
| `key_version` | 加密密钥版本 |
| `digits` | 验证码位数 |
| `period_seconds` | 时间窗口 |
| `algorithm` | TOTP 算法 |
| `allowed_drift_steps` | 允许的时间漂移 |
| `last_accepted_counter` | 最近接受的计数器，防止重复使用 |
| `is_confirmed` | 是否完成确认 |
| `expires_at` | 待确认注册的过期时间 |
| `last_used_at` | 最近使用时间 |

### 设计要点

- TOTP secret 加密保存。
- 支持待确认和已确认两种状态。
- `last_accepted_counter` 防止同一验证码被重复使用。
- `key_version` 支持密钥轮换。

## 4.2 `UserMFARecoveryCode`

| 项目 | 值 |
| --- | --- |
| ORM 类 | `UserMFARecoveryCode` |
| 表名 | `auth_mfa_recovery_code` |

### 用途

MFA 恢复码的一次性摘要记录。

### 主要字段

| 字段 | 设计用途 |
| --- | --- |
| `user_id` | 所属用户 |
| `pepper_version` | pepper 版本 |
| `digest` | 恢复码摘要 |
| `consumed_at` | 使用时间 |

### 设计要点

- 不保存恢复码明文。
- 每个恢复码只能使用一次。
- 使用 `pepper_version` 支持 pepper 轮换。

## 4.3 `StepUpGrant`

| 项目 | 值 |
| --- | --- |
| ORM 类 | `StepUpGrant` |
| 表名 | `auth_step_up_grant` |

### 用途

敏感操作前的短期 step-up 认证授权，不是登录会话。

### 主要字段

| 字段 | 设计用途 |
| --- | --- |
| `grant_digest` | 授权摘要，唯一 |
| `transport_digest` | 传输绑定摘要 |
| `principal_id` | 主体 ID |
| `security_epoch` | 安全版本 |
| `purpose` | step-up 用途 |
| `methods` | 满足的认证方式 |
| `traits` | 认证特征 |
| `authenticated_at` | 认证时间 |
| `expires_at` | 过期时间 |
| `revoked_at` | 撤销时间 |

### 设计要点

- 用于“刚完成一次强认证，可以执行敏感操作”的短期证明。
- 与用户当前 `security_epoch` 绑定。
- 有效期短，且可主动撤销。

---

# 5. 外部身份与机器凭证

这一组保存外部身份绑定、WebAuthn 凭证和 API Key。

## 5.1 `UserOAuthAccount`

| 项目 | 值 |
| --- | --- |
| ORM 类 | `UserOAuthAccount` |
| 表名 | `user_account_oauth` |

### 用途

用户与外部 OAuth 账号的绑定关系。

### 主要字段

| 字段 | 设计用途 |
| --- | --- |
| `user_id` | 所属用户 |
| `oauth_name` | OAuth 提供方名称 |
| `issuer` | OIDC issuer |
| `account_id` | 外部账号 ID |
| `account_email` | 外部账号邮箱 |
| `protected_tokens` | 加密后的 OAuth token envelope |
| `key_version` | 加密密钥版本 |
| `token_version` | token envelope 版本 |
| `scopes` | 授权 scopes |
| `token_expires_at` | token 过期时间 |
| `provider_user_data` | 提供方返回的用户信息 |
| `last_login_at` | 最近登录时间 |

### 唯一约束

```text
(oauth_name, account_id)
(user_id, oauth_name)
```

### 设计要点

- 一个外部账号只能绑定一个本地用户。
- 同一用户同一提供方只保留一个绑定。
- OAuth token 加密保存，不建单独 refresh token 表。

## 5.2 `UserPasskey`

| 项目 | 值 |
| --- | --- |
| ORM 类 | `UserPasskey` |
| 表名 | `auth_passkey` |

### 用途

已注册的 WebAuthn Passkey 凭证。

### 主要字段

| 字段 | 设计用途 |
| --- | --- |
| `credential_id` | WebAuthn credential ID，唯一 |
| `user_id` | 所属用户 |
| `public_key` | 公钥 |
| `sign_count` | 签名计数器 |
| `backup_eligible` | 是否支持备份 |
| `backup_state` | 当前是否已备份 |
| `user_verified` | 是否要求用户验证 |
| `aaguid` | 认证器标识 |
| `attestation_format` | attestation 格式 |
| `version` | 模型版本 |
| `display_name` | 展示名称 |
| `suspect` | 是否可疑 |
| `hardware_backed` | 是否硬件支持 |
| `last_used_at` | 最近使用时间 |

### 设计要点

- `credential_id` 唯一。
- `sign_count` 支持克隆检测。
- 保存认证器安全属性，便于风险评估。
- Passkey 公钥不需要加密。

## 5.3 `APIKey`

| 项目 | 值 |
| --- | --- |
| ORM 类 | `APIKey` |
| 表名 | `auth_api_key` |

### 用途

用于 API 和 MCP 鉴权的机器凭证。

### 主要字段

| 字段 | 设计用途 |
| --- | --- |
| `key_id` | Key 公开 ID，唯一 |
| `user_id` | 所属用户 |
| `name` | Key 名称 |
| `key_prefix` | 展示用前缀 |
| `key_hash` | Key 摘要 |
| `scopes` | 授权范围 |
| `restrictions` | 额外限制 |
| `rotated_from_id` | 轮换来源 Key |
| `expires_at` | 过期时间 |
| `revoked_at` | 撤销时间 |
| `overlap_until` | 轮换重叠期截止时间 |
| `last_used_at` | 最近使用时间 |

### 关系

```text
APIKey.user -> User
APIKey.rotated_from_id -> APIKey
```

### 设计要点

- 只保存 Key 摘要，不保存明文 Key。
- 支持密钥轮换和重叠期。
- 支持 scopes、restrictions、过期与撤销。
- 用于 API 和 MCP 机器身份认证。

---

# 6. 团队协作与标签

这一组负责团队、成员、邀请和标签。

## 6.1 `Team`

| 项目 | 值 |
| --- | --- |
| ORM 类 | `Team` |
| 表名 | `team` |

### 用途

协作团队主体。

### 主要字段

| 字段 | 设计用途 |
| --- | --- |
| `name` | 团队名称 |
| `description` | 描述 |
| `is_active` | 是否启用 |
| `slug` | 稳定标识 |

### 关系

```text
Team.members             -> TeamMember
Team.invitations         -> TeamInvitation
Team.pending_invitations -> TeamInvitation
Team.tags                -> Tag
```

## 6.2 `TeamMember`

| 项目 | 值 |
| --- | --- |
| ORM 类 | `TeamMember` |
| 表名 | `team_member` |

### 用途

用户与团队的成员关系。

### 主要字段

| 字段 | 设计用途 |
| --- | --- |
| `user_id` | 用户外键 |
| `team_id` | 团队外键 |
| `role` | 团队角色 |
| `is_owner` | 是否团队所有者 |

### 唯一约束

```text
(user_id, team_id)
```

### 团队角色

```python
class TeamRoles(StrEnum):
    ADMIN = "ADMIN"
    MEMBER = "MEMBER"
```

### 设计要点

- 同一用户不能重复加入同一团队。
- 团队权限目前由 `ADMIN/MEMBER` 枚举和业务逻辑表达，没有单独团队权限表。

## 6.3 `TeamInvitation`

| 项目 | 值 |
| --- | --- |
| ORM 类 | `TeamInvitation` |
| 表名 | `team_invitation` |

### 用途

待接受或已接受的团队邀请。

### 主要字段

| 字段 | 设计用途 |
| --- | --- |
| `team_id` | 团队外键，级联删除 |
| `email` | 被邀请邮箱，索引 |
| `role` | 加入后的团队角色 |
| `is_accepted` | 是否已接受 |
| `invited_by_id` | 邀请人 ID，用户删除后设为 NULL |
| `invited_by_email` | 邀请人邮箱快照 |

### 设计要点

- 保存邀请人邮箱快照，便于邀请人删除后仍能展示历史信息。
- 邀请与团队级联删除。
- 通过 `is_accepted` 区分待处理和已接受状态。

## 6.4 `Tag`

| 项目 | 值 |
| --- | --- |
| ORM 类 | `Tag` |
| 表名 | `tag` |

### 用途

团队或资源的分类标签。

### 主要字段

| 字段 | 设计用途 |
| --- | --- |
| `name` | 标签名称 |
| `description` | 标签描述 |
| `slug` | 稳定唯一标识 |

### 关系

```text
Tag.teams -> Team
  通过 team_tag
```

## 6.5 `team_tag`

| 项目 | 值 |
| --- | --- |
| 类型 | SQLAlchemy Core Table |
| 表名 | `team_tag` |
| 文件 | `src/py/app/db/models/_team_tag.py` |

### 用途

团队与标签的多对多关联表。

### 字段

| 字段 | 设计用途 |
| --- | --- |
| `team_id` | 团队外键，复合主键 |
| `tag_id` | 标签外键，复合主键 |

### 设计要点

- 复合主键避免重复关联。
- 两端都使用 `ON DELETE CASCADE`。
- 不是 ORM 类，而是 Core Table。

---

# 7. 审计

## 7.1 `AuditLog`

| 项目 | 值 |
| --- | --- |
| ORM 类 | `AuditLog` |
| 表名 | `audit_log` |
| 文件 | `src/py/app/db/models/_audit_log.py` |

### 用途

系统事件、安全事件和管理员操作审计。

### 主要字段

| 字段 | 设计用途 |
| --- | --- |
| `actor_id` | 操作者用户 ID，可空 |
| `actor_email` | 操作者邮箱快照 |
| `action` | 事件动作，索引 |
| `target_type` | 目标类型，索引 |
| `target_id` | 目标 ID，索引 |
| `target_label` | 目标展示名称 |
| `details` | 结构化详情 JSON |
| `ip_address` | 客户端 IP |
| `user_agent` | 客户端 User-Agent |

### 关系

```text
AuditLog.actor -> User
```

### 设计要点

- `actor_id` 外键使用 `ON DELETE SET NULL`，删除用户不会删除审计记录。
- 同时保存 `actor_email` 快照，用户删除后仍能保留审计上下文。
- `action`、`target_type`、`target_id` 建索引，便于安全审计查询。
- 详细信息使用 `JsonB`，便于记录不同事件结构。

---

# 8. 后台任务

这一组表来自 `litestar-queues`，用于 PostgreSQL 持久化后台任务。

## 8.1 `QueueTask`

| 项目 | 值 |
| --- | --- |
| 项目别名 | `QueueTask` |
| 实际 ORM 类 | `QueueTaskModel` |
| 表名 | `queue_task` |

### 用途

后台任务主体记录。

### 主要字段

| 字段 | 设计用途 |
| --- | --- |
| `task_name` | 注册任务名称 |
| `task_args` | 位置参数 |
| `task_kwargs` | 关键字参数 |
| `queue` | 队列名称 |
| `execution_backend` | 执行后端 |
| `execution_profile` | 执行配置 |
| `execution_ref` | 外部执行引用 |
| `worker_id` | 当前 worker |
| `status` | pending/running/completed 等状态 |
| `priority` | 优先级 |
| `max_retries` | 最大重试次数 |
| `retry_count` | 当前重试次数 |
| `scheduled_at` | 计划执行时间 |
| `expires_at` | 过期时间 |
| `queued_at` | 入队时间 |
| `started_at` | 开始时间 |
| `completed_at` | 完成时间 |
| `heartbeat_at` | Worker 心跳时间 |
| `dispatch_checked_at` | 外部派发检查时间 |
| `result` | 执行结果 |
| `error` | 错误信息 |
| `task_key` | 幂等/唯一性 key |
| `metadata` | 扩展元数据 |

### 设计要点

- 任务持久化在 PostgreSQL，不从进程内存恢复。
- 支持调度、重试、优先级、取消、过期和外部执行。
- `heartbeat_at` 用于检测失联 Worker 和 stale recovery。
- `execution_ref` 支持外部执行后端。
- `result` 和 `error` 直接保存在任务记录中。

## 8.2 `QueueTaskReservation`

| 项目 | 值 |
| --- | --- |
| 项目别名 | `QueueTaskReservation` |
| 实际 ORM 类 | `QueueTaskReservationModel` |
| 表名 | `queue_task_reservation` |

### 用途

任务永久唯一性预留。

### 主要字段

| 字段 | 设计用途 |
| --- | --- |
| `identity_key` | 唯一性标识 |
| `task_id` | 关联任务 ID |
| `task_name` | 任务名称 |

### 设计要点

用于 `unique_until="forever"` 类任务的永久去重，避免仅依赖临时任务记录。

## 8.3 `QueueEventHistory`

| 项目 | 值 |
| --- | --- |
| 项目别名 | `QueueEventHistory` |
| 实际 ORM 类 | `QueueEventHistoryModel` |
| 表名 | `queue_task_event_history` |

### 用途

后台任务生命周期、进度和日志事件历史。

### 主要字段

| 字段 | 设计用途 |
| --- | --- |
| `event_id` | 事件 ID |
| `event_type` | 事件类型 |
| `task_id` | 任务 ID |
| `task_name` | 任务名称 |
| `queue` | 队列 |
| `worker_id` | Worker ID |
| `execution_backend` | 执行后端 |
| `execution_profile` | 执行配置 |
| `actor_type` | 操作者类型 |
| `actor_id` | 操作者 ID |
| `level` | 日志级别 |
| `message` | 事件消息 |
| `stage` | 执行阶段 |
| `scope` | 事件范围 |
| `scope_key` | 范围键 |
| `detail_json` | 结构化详情 |
| `progress_current` | 当前进度 |
| `progress_total` | 总进度 |
| `progress_percent` | 进度百分比 |
| `duration_ms` | 耗时 |
| `sequence` | 同一任务内事件序号 |
| `occurred_at` | 发生时间 |

### 设计要点

- 支持实时任务事件、进度和 SSE/WebSocket 展示。
- `sequence` 保证任务内事件顺序。
- 详情使用 JSON，兼容不同任务类型。

## 8.4 `QueueMaintenance`

| 项目 | 值 |
| --- | --- |
| 项目别名 | `QueueMaintenance` |
| 实际 ORM 类 | `QueueMaintenanceModel` |
| 表名 | `queue_maintenance` |

### 用途

分布式 maintenance 协调和锁。

### 主要字段

| 字段 | 设计用途 |
| --- | --- |
| `name` | 维护任务名称 |
| `token` | 所有者 token |
| `expires_at` | 锁过期时间 |

### 设计要点

多个 Worker/维护进程竞争同一维护任务时，通过带过期时间的 token 避免重复执行。

---

# 9. 公共设计约定

## 9.1 UUIDv7 审计基类

大部分业务模型继承：

```python
UUIDv7AuditBase
```

统一提供：

```text
id
created_at
updated_at
```

主键使用 UUIDv7：

- 全局唯一
- 可按时间近似排序
- 比随机 UUID 更有利于数据库索引

## 9.2 敏感数据不明文保存

| 数据 | 存储形式 |
| --- | --- |
| 密码 | Argon2 hash |
| API Key | `key_hash` |
| 验证/重置 token | `token_hash` |
| MFA 恢复码 | `digest` |
| MFA secret | `secret_ciphertext` |
| OAuth token | `protected_tokens` |
| OAuth PKCE/nonce | `protected_payload` |
| 会话绑定 | `binding_digest` |
| step-up grant | `grant_digest` |

## 9.3 删除策略

用户拥有的安全数据通常使用：

```sql
ON DELETE CASCADE
```

包括：

```text
auth_session
auth_purpose_token
auth_mfa_factor
auth_mfa_recovery_code
auth_mfa_login_challenge
auth_passkey
auth_oauth_transaction
auth_api_key
user_account_oauth
team_member
```

审计日志和邀请人引用使用：

```sql
ON DELETE SET NULL
```

以保留历史记录。

## 9.4 PII 标记

部分模型声明 `__pii_columns__`：

```text
User: name, email, username, phone, avatar
Team: name, description
UserOAuthAccount: oauth_name, account_email, account_id
```

该标记可用于数据治理、脱敏和审计输出。

## 9.5 当前没有单独建模的内容

- 没有 `permission` / `role_permission` 表
- 没有单独的 Team Permission 表
- 没有单独的 OAuth Refresh Token 表
- 没有单独的登录设备表
- 没有单独的邮箱验证 token 表
- 没有单独的后台任务结果表

对应能力分别由以下设计承载：

```text
角色权限       -> Role + 业务代码
团队权限       -> TeamMember.role
OAuth refresh  -> UserOAuthAccount.protected_tokens
登录设备       -> UserSession.display_metadata
邮箱验证 token -> PurposeToken
任务结果       -> QueueTask.result
```

---

# 10. 关系概览

```text
User
├── UserRole ───────────── Role
├── UserSession
├── UserOAuthAccount
├── UserMFAFactor
├── UserMFARecoveryCode
├── UserPasskey
├── APIKey
├── TeamMember ─────────── Team
│                           ├── TeamMember
│                           ├── TeamInvitation
│                           └── Tag (through team_tag)
└── AuditLog.actor
```

认证流程：

```text
User / 匿名流程
├── PurposeToken
├── MFALoginChallenge
├── PasskeyChallenge
├── OAuthTransaction
└── StepUpGrant
```

任务系统：

```text
QueueTask
├── QueueTaskReservation
└── QueueEventHistory

QueueMaintenance
```

---

# 11. 文件映射

| 文件 | ORM / Table |
| --- | --- |
| `_user.py` | `User` |
| `_role.py` | `Role` |
| `_user_role.py` | `UserRole` |
| `_oauth_account.py` | `UserOAuthAccount` |
| `_security.py` | `UserSession`、`AppStore`、`PurposeToken`、MFA、Passkey、OAuth transaction、APIKey |
| `_team.py` | `Team` |
| `_team_member.py` | `TeamMember` |
| `_team_invitation.py` | `TeamInvitation` |
| `_team_roles.py` | `TeamRoles` 枚举 |
| `_tag.py` | `Tag` |
| `_team_tag.py` | `team_tag` Core Table |
| `_audit_log.py` | `AuditLog` |
| `_queues.py` | Queue ORM 重导出 |

---

# 12. 快速核对

列出所有映射表和类：

```powershell
uv run python -c "from sqlalchemy import inspect; import app.db.models as m; [print(getattr(m, n).__name__, getattr(m, n).__tablename__) for n in m.__all__ if hasattr(getattr(m, n), '__mapper__')]"
```

确认登录会话表：

```powershell
uv run python -c "from app.db.models import UserSession; print(UserSession.__tablename__)"
```

预期输出：

```text
auth_session
```
