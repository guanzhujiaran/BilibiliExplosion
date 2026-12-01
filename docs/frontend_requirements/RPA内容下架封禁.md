# RPA 内容管理端全量视图与下架封禁（前端需求）

> 后端计划书：`docs/rpa-内容下架封禁计划书.md`
> 涉及页面：管理后台「动作管理」（新增）、「工作流管理」（增补）

## 背景

管理后台原本只有「工作流管理」（root 专属），动作（自定义 Action）没有跨作者视图；
治理手段也只有作者侧启停，root 无法强制下架且不会通知作者。

后端本次新增：

- `POST /api/admin/rpa/action/list` 全量动作列表（名称/作者/公开/启用/封禁筛选 + 排序分页）
- `POST /api/admin/rpa/action/get` 动作详情（含 steps，用于巡检）
- `POST /api/admin/rpa/action/ban` / `unban` 下架封禁 / 解除封禁
- `POST /api/admin/rpa/workflow/ban` / `unban` 工作流下架封禁 / 解除封禁
- 工作流列表 / 动作列表响应新增封禁字段

封禁语义：立即 `is_public=False`（社区下架）+ `is_enabled=False`（禁止执行/调度），
作者不可自行恢复，只能由管理端解封；封禁/解封均向作者发站内系统通知。

## 一、动作管理页（新增）

### 1. 位置与权限

- 新页面 `src/views/rpa-browser/admin/ActionAdmin.vue`，接口封装
  `src/views/rpa-browser/admin/actionAdminApi.ts`；
- 路由挂在 `ADMIN` 下：

```ts
{
  path: 'rpa/action',
  name: 'ADMIN_RPA_ACTION',
  component: () => import('@/views/rpa-browser/admin/ActionAdmin.vue'),
  meta: { title: '动作管理', requiresMessageRoot: true, hidden: true }
}
```

- `AdminLayout.vue` 的「RPA 管理」组内 root 可见：`动作管理`（`ADMIN_RPA_ACTION`）、
  `工作流管理`（`ADMIN_WORKFLOW`，既有）；
- 页面内保留 `isRoot` 兜底：非 root 显示 `el-empty description="无权限访问，需要 root 权限"`。

### 2. 筛选工具栏

| 控件 | 说明 |
| --- | --- |
| 名称输入 | 模糊搜索，回车/查询按钮触发 |
| 作者 mid 输入 | 数字，非法不提交 |
| 可见性下拉 | 全部 / 公开 / 私有 |
| 启用状态下拉 | 全部 / 启用 / 停用 |
| 封禁状态下拉 | 全部 / 已封禁 / 正常 |
| 查询 / 重置 / 刷新 | 与工作流管理页同款按钮与图标 |

### 3. 表格列（el-table-v2，行高 56，分页吸底）

| 列 | 内容 |
| --- | --- |
| 作者 | `mid` |
| 名称 | 截断 + title 提示 |
| 版本 | `version` + `content_hash` 前 8 位（弱化展示） |
| 步骤 | `steps_count` |
| 可见性 | `el-tag` 公开/私有 |
| 启用 | `el-tag` 开关状态（只读展示，不做行内开关：治理入口统一走封禁） |
| 封禁 | `el-tag type="danger">已封禁` + `ban_reason` 悬浮；正常显示「-」 |
| 更新时间 | 时间戳格式化 |
| 操作 | `详情` / `封禁`（或 `解封`） |

### 4. 封禁 / 解封弹窗

- 点击「封禁」→ `ElDialog`：
  - 只读信息：动作名、`action_id`、作者 mid、当前可见性
  - `el-input type="textarea"` 必填「封禁原因」（≤500 字，未填时确认按钮禁用）
  - `el-checkbox`「站内通知作者」默认勾选
  - 二次确认文案：封禁后动作将从社区下架、停止执行，作者需联系管理员解封
- 点击「解封」→ `ElMessageBox.confirm`（可选填原因用弹窗表单，原因非必填）；
- 成功后刷新当前页并 `ElMessage.success`，失败展示后端 `msg`。

### 5. 详情抽屉 / 弹窗

- 展示动作基础信息 + 封禁信息（原因/时间/操作人）+ steps 数量；
- steps 以只读 JSON 代码块展示（`<pre>` + `overflow-auto`），用于巡检内容；
- 入口：行内「详情」。

### 6. 接口接入

新建 `actionAdminApi.ts`，使用 `client.post` 直连（与 `workflowAdminApi.ts` 一致，
**不修改 hey-api 生成代码、不重新生成 SDK**）：

```ts
const BASE = '/api/admin/rpa/action'
listActionsAdmin(body)   // /list
getActionAdmin(id)       // /get
banActionAdmin(body)     // /ban   { action_id, reason, notify }
unbanActionAdmin(body)   // /unban { action_id, reason, notify }
```

类型（与后端一致，时间字段为秒级时间戳）：

```ts
interface AdminActionItem {
  id: number; action_id: number; mid: string; name: string; version: string
  content_hash: string; action_type: string; description: string
  steps_count: number; tags: string[]; is_enabled: boolean; is_public: boolean
  is_banned: boolean; ban_reason: string; banned_at: number | null; banned_by: string | null
  likes_count: number; reports_count: number; is_verified: boolean; forks_count: number
  forked_from_id: number | null; created_at: number; updated_at: number
}
```

## 二、工作流管理页（增补）

- 表格新增「封禁」列（`已封禁` 标签 + 原因悬浮）；
- 筛选栏新增「封禁状态」下拉（全部 / 已封禁 / 正常），请求体字段 `is_banned`；
- 行内操作新增「封禁 / 解封」，弹窗与动作管理页一致（原因必填 + 通知勾选）；
- 既有「启用开关」保留，但已封禁行禁用开关（悬停提示「已封禁，请先解封」）。

## 三、样式与规范

- 全部 Tailwind 语义化主题类，禁止 `<style>` 与 `:style`；
- 不使用 `size="small"`；
- 功能元素带 BEM 语义 class 与 `id`：
  - 容器 `rpa-action-admin` / `rpa-workflow-admin`
  - 筛选 `rpa-action-admin__toolbar`
  - 表格 `rpa-action-admin__table`
  - 封禁按钮 `id="action-ban-{action_id}"` / `id="workflow-ban-{workflow_id}"`
  - 确认按钮 `id="content-ban-submit"`

## 验收

1. root 可从管理后台侧栏进入「动作管理」，看到全部用户动作（含他人私有动作）；
2. 按「已封禁」筛选能查到刚封禁的动作；
3. 封禁动作时原因未填 → 提交按钮禁用；提交成功 → 列表该行显示「已封禁」+ 原因；
4. 被封禁动作在社区广场与作者动作编辑页均不可用（后端拦截，前端展示原因提示）；
5. 工作流管理页封禁工作流后，该工作流定时任务停止、手动运行被拒；
6. 封禁/解封后作者收到站内通知（标题含资源名与 ID，正文含原因）；
7. 非 root 用户直接访问 `/app/admin/rpa/action` 显示 404。
