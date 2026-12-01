# RPA 内容管理端全量视图与下架封禁计划书

> 涉及仓库：`RPA-Browser`（后端）、`Vue3FrontEndDemoExercise`（前端管理后台）
> 关联：`docs/rpa-workflow-调度外壳计划书.md`（工作流=调度外壳）、`docs/be-message-统一计划书.md`（站内通知通道）
> 前端需求：`docs/frontend_requirements/RPA内容下架封禁.md`

## 1. 背景与目标

### 1.1 现状

- 管理后台已有「工作流管理」（`app/controller/v1/admin/workflow_admin_router.py`，仅 root）：
  跨作者查看、启停、删除、运行记录。
- **动作（CompositeAction）没有任何管理端视图**：root 只能像普通用户一样在自己的动作库里看，
  无法跨作者巡检公开动作。
- 治理手段只有作者侧的 `is_enabled`（作者自己停用）与审批/举报，**没有管理端强制下架的
  独立状态**：root 停用动作后，作者可以自己再点启用；root 删除则是物理删除、不可追溯。
- 内容被处理时，作者**不会被通知**，只能自己发现动作/工作流突然跑不了。

### 1.2 目标

1. 管理后台能查看**全部用户**的动作与工作流（跨作者列表 + 详情）。
2. 对不合规内容执行**下架封禁**：立即从社区消失、禁止执行、作者不可自行恢复，只能由管理端解封。
3. 封禁 / 解封都向作者发**站内系统通知**（be-message `msg_notify`），说明原因与恢复路径。

### 1.3 非目标

- 不做级联封禁：作者 B Fork 了作者 A 的动作，A 的动作被封禁不影响 B 的副本（Fork 是快照），
  但 B 的副本若直接引用 A 的动作（未 Fork 的公开引用）会在运行时被前置校验拦截并提示原因。
- 不改举报/审批链路（治理入口仍是 root 管理页，举报审核后续可复用同一封禁服务）。

## 2. 数据模型（RPA-Browser）

### 2.1 `CommunityResourceBase` 增字段

文件：`app/models/database/workflow/models.py`（`CompositeActionModel` / `UserWorkflow` 共同基类）

| 字段 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `is_banned` | `bool` | `False` | 是否已被管理端下架封禁（索引，管理端按此筛选） |
| `ban_reason` | `str(500)` | `""` | 封禁原因（下架通知 + 用户侧展示） |
| `banned_at` | `datetime \| None` | `None` | 封禁时间 |
| `banned_by` | `str(255) \| None` | `None` | 执行封禁的管理员 mid（字符串，兼容雪花 mid） |

**与 `is_enabled` 的语义分离**（关键）：

| 状态 | 谁可以改 | 含义 |
| --- | --- | --- |
| `is_enabled` | 作者本人 | 我没有在用这个动作/工作流 |
| `is_banned` | 只有管理端 | 平台认定内容不合规，强制下架封禁 |

封禁时同时置 `is_enabled=False`、`is_public=False`（下架），但**解封时不自动恢复 `is_public`**
（重新公开需作者自行走发布审批），`is_enabled` 恢复为 `True`。

### 2.2 迁移

`alembic/versions/20261201_content_ban.py`（`down_revision = 20261125_fp_real_version`）：
两张表各加 4 列 + `is_banned` 索引，`is_banned` 与 `ban_reason` 带 server_default（存量行为 False / 空串）。
服务启动时 `alembic_auto_migrate` 自动 upgrade head。

## 3. 后端服务

### 3.1 封禁服务 `app/services/content_ban.py`

```
ban_action(action_id, operator_mid, reason)      -> CompositeActionModel
unban_action(action_id, operator_mid, reason)    -> CompositeActionModel
ban_workflow(workflow_id, operator_mid, reason)  -> UserWorkflow
unban_workflow(workflow_id, operator_mid, reason)-> UserWorkflow
```

- 封禁动作：`is_banned=True / ban_reason / banned_at / banned_by`，同时 `is_public=False`、`is_enabled=False`；
- 封禁工作流：同上 + `remove_workflow_job(workflow_id)`（先摘定时任务，避免封禁后仍被 cron 拉起）；
- 解封：清空封禁字段、`is_enabled=True`；工作流解封后 `sync_workflow_job` 重新按 cron 注册；
- 已封禁再封禁 / 未封禁解封：幂等返回当前模型，不重复发通知；
- 每次操作写 `log_admin_action`（`action:ban` / `action:unban` / `workflow:ban` / `workflow:unban`）。

### 3.2 站内通知

复用 `app/services/mq/rpc_notify.py::publish_notify`（be-message `message.notify.rpc.publish_notify`）：

- 标题：`动作已下架: {name} (#{action_id}, {yyyy-MM-dd HH:mm})` / `动作已恢复: ...`；
  工作流同理。**标题带资源 ID 与时间**：be-message 侧按 `(target_value, title)` 幂等，
  不带时间会导致「解封后再封禁」被误判为重复而静默丢弃。
- 正文：资源名、资源 ID、处理原因、当前状态、可恢复说明、申诉/查看入口；
- `jump_url`：动作 → `/app/rpa-browser/actions`，工作流 → `/app/rpa-browser/workflows`；
- 通知是**弱依赖**：RPC 未连接 / 超时只告警，不影响封禁落库（与运行通知同口径）。

### 3.3 管理端接口

路由前缀 `/api/admin/rpa`（`settings.admin_base_path`），守卫 `require_root`（与既有工作流管理一致）。

新增 `AdminActionRouterPath`（`app/models/router/router_prefix.py`）：

| 路径 | 说明 |
| --- | --- |
| `POST /action/list` | 全量动作列表：名称 / 作者 mid / 公开 / 启用 / 封禁 筛选 + 排序分页 |
| `POST /action/get` | 动作详情（含 steps、tags，用于巡检） |
| `POST /action/ban` | 下架封禁（必填 reason） |
| `POST /action/unban` | 解除封禁 |

`AdminWorkflowRouterPath` 增补：

| 路径 | 说明 |
| --- | --- |
| `POST /workflow/ban` | 下架封禁工作流（必填 reason） |
| `POST /workflow/unban` | 解除封禁 |

请求/响应模型（`app/models/system/content_ban.py`，全部 pydantic）：

- `BanContentRequest{ target_type, target_id, reason, notify }`
- `UnbanContentRequest{ target_type, target_id, reason, notify }`
- `ContentBanResultResponse{ target_type, target_id, mid, name, is_banned, ban_reason, banned_at, banned_by, notified }`
- `ActionAdminListRequest{ page, per_page, name, mid, is_public, is_enabled, is_banned, sort_by, sort_order }`
- `ActionAdminListItemResponse`

时间字段按项目规范用 `OptionalUnixTime`（新增字段只增不改存量口径）。

`WorkflowAdminListItemResponse` / `WorkflowAdminListRequest` / `WorkflowDetailResponse` /
`WorkflowListItemResponse` / `CompositeActionDetailResponse` / `CompositeActionListItemResponse`
增补封禁字段（列表/详情都返回，作者能在自己的页面看到「已被下架 + 原因」）。

### 3.4 用户侧约束（封禁后一律拒绝）

| 位置 | 行为 |
| --- | --- |
| `precheck._load_normalized_steps` | 关联动作 `is_banned` → `WorkflowRunnerError("关联的动作已被下架封禁: 原因")` |
| `workflow_router.run_saved_workflow` | 工作流 `is_banned` → 拒绝运行；关联动作 `is_banned` → 拒绝运行 |
| `workflow_scheduler.is_schedulable` / `list_scheduling` | `is_banned` 的工作流不注册 cron |
| `workflow_crud._apply_scope_filter` | 公开/社区/认证分支额外要求 `is_banned == false`（封禁时已置 `is_public=False`，此处防脏数据） |
| `action_crud._apply_scope_filter` / `_apply_filter_type` | 同上（`private` 分支保留，作者仍能看到自己被下架的内容） |
| `action_router.update_custom_action` | 被禁动作禁止编辑 / 改公开 / 改配置 |
| `action_router.fork_custom_action` | 上游被禁 → 拒绝 Fork |
| `action_crud.fork_deep` / `sync_from_upstream` | 上游被禁按「不可用」处理（同步保留本地副本但不覆盖） |
| `workflow_router.update_workflow` / set_enabled | 被禁工作流禁止更新与启用 |

## 4. 前端管理后台

- 新增「动作管理」页 `src/views/rpa-browser/admin/ActionAdmin.vue`
  + 接口封装 `actionAdminApi.ts`（沿用 `workflowAdminApi.ts` 的 `client.post` 直连方式，
  **不重新生成 hey-api SDK**）。
- 「工作流管理」页增补封禁列与封禁/解封操作。
- 路由：`/app/admin/rpa/action`（`ADMIN_RPA_ACTION`，`requiresMessageRoot`）。
- 菜单：「RPA 管理」组内 root 可见「动作管理」「工作流管理」。
- 封禁弹窗：必填原因、默认勾选「站内通知作者」，展示资源名 / 作者 / ID。

## 5. 兼容与回滚

- 新增字段全部有默认值，存量数据无需回填；旧前端不传新字段不受影响。
- 封禁状态只在管理端接口与执行前置校验处生效，回滚时删列即可恢复原行为。
- `is_public=False` 与 `is_enabled=False` 是既有字段，误封可由管理端解封恢复启用状态，
  但原公开状态需作者重新申请发布（这是有意的安全取向）。

## 6. 验证清单

- [ ] `alembic upgrade head` 在本地 MySQL 成功，`compositeactionmodel` / `userworkflow` 新增 4 列 + 索引；
- [ ] 管理端 `/action/list` 能跨作者列出全部动作，`is_banned` 筛选生效；
- [ ] 封禁动作后：社区列表消失、作者动作页显示「已下架 + 原因」、关联工作流运行被拒；
- [ ] 封禁工作流后：cron 任务被摘除、手动运行被拒、解封后按 cron 重新注册；
- [ ] 作者收到站内通知（`msg_notify`），内容含原因与跳转链接；重复封禁不重复投递；
- [ ] 管理端审计日志出现 `action:ban` / `workflow:ban` / 解封记录。
