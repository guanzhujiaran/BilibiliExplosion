# 用户资料（昵称 / 个性签名）审核管理页 前端需求

> 版本：2.72.0　后端：be-message-service　状态：已实现（2026-12-06）
> 相关后端实现：`app/api/user_profile_audit.py`、`app/services/user/profile_audit.py`
>
> 前端实现：
> - 视图 `src/views/admin/UserProfileAuditView.vue`
> - 路由 `user-profile-audit` / 路由名 `ADMIN_USER_PROFILE_AUDIT`（`src/router/index.ts`、`src/models/router/index.ts`）
> - 侧栏入口「用户管理端 → 资料审核」（`src/views/admin/AdminLayout.vue`）
> - API 封装 `fetchUserProfileAuditList`（`src/api/notify/moment-api.ts`），处置复用 `auditApproveByBiz` / `auditRejectByBiz`

## 1. 背景与语义（务必先读）

昵称 / 个性签名是**先发后审**，与动态、头像的「先审后发」不同：

1. 用户改昵称 / 签名 **即时生效**（写入前已有同步文本审核拦截高危词，
   命中直接 `422`，前端照常提示错误）；
2. 系统同时落一张 `normal`（已通过）**资料审核单** —— 状态机的**起点就是「已通过」**；
3. 管理端只做**事后处置**：驳回（`rejected`）或下架（`hidden`），
   处置时后端把该字段的公开值**回滚到变更前的旧值**；恢复（`approve`）写回新值。

因此管理页**没有「待审核队列」**，默认列表应展示 **全部单据**，供管理员排查 / 处置。

## 2. 接口清单（后端已就绪，前端 SDK 需重新生成）

| 用途 | 方法 | 路径 | 守卫 |
|---|---|---|---|
| 审核列表 | GET | `/api/v1/user/profile/audit/list` | `role=root` |
| 审核统计 | GET | `/api/v1/user/profile/audit/statistics` | `role=root` |
| 处置 / 恢复 | POST | `/api/v1/audit/approve`、`/api/v1/audit/reject` | `role=root` |

> 处置复用**通用审核接口**：`bizType = "user_profile"`（`InteractionBizTypeEnum.USER_PROFILE = 16`），
> `bizId = 单据 pk`（字符串传入）。不要另建处置接口。

### 2.1 列表 `GET /api/v1/user/profile/audit/list`

Query：

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `auditStatus` | string? | 无（全部） | `NORMAL` / `REJECTED` / `HIDDEN` |
| `page_num` | int | 1 | |
| `page_size` | int | 20 | ≤ 50 |

响应 `items[]` 字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `pk` | int | 单据主键（= `bizId`，处置时原样传回，**字符串化**） |
| `midStr` | string | 资料所属用户 UID（前端整数一律用字符串，防精度丢失） |
| `field` | string | `uname` / `sign` |
| `fieldLabel` | string | `昵称` / `个性签名` |
| `value` | string? | 当前生效值（**可能含违规内容**，展示时务必转义，禁止渲染 HTML） |
| `fallbackValue` | string? | 变更前旧值（处置后回到它） |
| `authorName` | string? | 用户当前昵称（pptr 回查） |
| `authorAvatar` | string? | 用户头像（pptr 回查） |
| `auditStatus` | string | `NORMAL` / `REJECTED` / `HIDDEN` |
| `auditReason` | string? | 最近一次处置原因 |
| `auditOperatorMidStr` | string? | 处置人 UID |
| `auditedAt` | int? | 处置时间（**秒级时间戳**） |
| `createdAt` | int? | 创建时间（**秒级时间戳**） |

### 2.2 处置 / 恢复（通用审核接口）

通过（恢复）：

```json
{ "bizType": "user_profile", "bizId": "<pk>", "remark": "复核通过" }
```

驳回：

```json
{ "bizType": "user_profile", "bizId": "<pk>", "rejectReason": "昵称含违规词", "remark": "" }
```

- 成功：`code=0`，`data.data` 为该单据最新快照；
- 单据不存在：`code=404`；
- 非法流转（如已 `HIDDEN` 再驳回）：后端抛 `StateTransitionError`，接口返回 4xx/500，
  前端刷新列表后重新判断可用操作。

### 2.3 统计

`GET /api/v1/user/profile/audit/statistics` → `{ total, byStatus: { normal, rejected, hidden } }`。
也可走全局入口 `GET /api/v1/community/audit/statistics?bizType=user_profile`（同一口径）。

## 3. 页面结构

### 3.1 路由与入口

- 路由：`/admin/user-profile-audit`（与 `/admin/avatar-audit` 同级）；
- 入口：管理后台「社区治理 / 审核中心」侧栏，标题**资料审核**；
- 权限：`role=root`，非 root 不显示入口（与头像审核一致）。

### 3.2 布局

```
┌ 顶部统计卡：全部 N / 已通过 N / 已驳回 N / 已下架 N ┐
├ 筛选栏：状态（全部 / 已通过 / 已驳回 / 已下架）      ┤
├ 表格（分页，默认 20 条/页）                          ┤
└ 分页吸底                                            ┘
```

表格列：

1. 用户（`authorAvatar` + `authorName` + `midStr`，点击可跳用户空间）；
2. 字段（`fieldLabel` 标签）；
3. 当前值（`value`，长文本截断 + 悬浮全文，纯文本转义）；
4. 变更前值（`fallbackValue`，同上）；
5. 状态（`auditStatus` → 已通过 / 已驳回 / 已下架，用语义色）；
6. 处置人 + 处置时间（`auditOperatorMidStr` / `auditedAt`）；
7. 操作：
   - `NORMAL` → 「驳回」（回滚公开值）；
   - `REJECTED` / `HIDDEN` → 「恢复」；
   - 操作按钮需二次确认，驳回必须填写原因（≤500 字）。
   - **「下架」不在本页提供**：通用审核接口只有 approve / reject，`hide` 由服务端内部
     处置链路（如举报成立）调用；`HIDDEN` 仅作为历史 / 内部状态展示与恢复入口。

### 3.3 交互细则

- 驳回 / 下架成功后：Toast「已处理，公开资料已回滚」，并 `refresh` 当前页；
- 恢复成功后：Toast「已恢复展示」，刷新；
- 空状态：全部筛选下提示「暂无资料变更记录」；
- 列表默认按 `updatedAt` 倒序（后端已排序，前端不要再二次排序）；
- 时间一律用 `formatUnixTime(ts)` 展示，**不要**按字符串解析。

## 4. 文案（统一措辞，勿自造）

| 状态/动作 | 文案 |
|---|---|
| `NORMAL` | 已通过（先发后审） |
| `REJECTED` | 已驳回 |
| `HIDDEN` | 已下架 |
| 驳回确认框标题 | 确认驳回该昵称/签名？ |
| 驳回确认框说明 | 处理后该字段将回滚为变更前的值，并站内通知用户。 |
| 恢复确认框标题 | 确认恢复该昵称/签名？ |
| 恢复确认框说明 | 恢复后新值会重新写回用户公开资料，并站内通知用户。 |

## 5. SDK 说明

SDK 已重新生成，`src/api/community/hey-api/services/UserProfileAuditService.gen.ts` 提供
`userProfileAuditListApiV1UserProfileAuditListGet` / `...StatisticsGet`，枚举
`InteractionBizTypeEnum.USER_PROFILE = 16` 已同步。业务层只在
`src/api/notify/moment-api.ts` 封装，视图不得直接调用生成的 SDK，也不得手写 `fetch`。

> 数据概览卡片（`StatsOverviewCards.vue`）暂未加资料维度：该域没有「待审核」计数，
> 待办口径与其它域不同，后续如需要可单独加「已处置」卡片。

## 6. 验收清单

> 2026-12-06 已用 Playwright（root 登录态）实跑 `/app/admin/user-profile-audit`：
> 统计卡「资料变更单据总数 1 / 已通过 1」、四个状态 Tab、表格行
> （用户头像 + mid、字段标签、当前值、变更前值、状态、处置信息、驳回按钮）
> 全部正常渲染，无页面 console error。下列后续项待人工回归。

- [ ] 列表能按状态筛选、分页正确、时间戳格式化正确；
- [ ] 昵称 / 签名两类单据都能处置，操作后 `value` 与 `fallbackValue` 展示符合预期；
- [ ] 驳回 / 下架必须填原因，原因为空时按钮禁用；
- [ ] 非 root 用户访问路由被拦（与既有管理页一致）；
- [ ] 处置后用户空间 / 头部 `x-bili-uname` 刷新为新旧值（后端 pptr 已回滚）；
- [ ] 违规文本按纯文本渲染，无 XSS。
