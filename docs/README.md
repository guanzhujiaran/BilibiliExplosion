# docs 索引

> 本目录只保留**进行中 / 规范 / 运维**文档。已落地的计划书与前端需求文档已删除，
> 原文可在 git 历史中查到（`git log --all -- docs/<文件名>`，或 `git show <commit>:docs/<文件名>`）。
> 下面是被删文档所对应能力的简要介绍；保留文档里出现的已归档链接，请按文件名在 git 历史中检索。

## 1. 已实现能力简介

### be-bilibili-crawler

- **LLM 槽位并行**：并发闸按 `(base_url, model_name, token)` 槽位各 1 并发，同 key 跨进程互斥、不同 key 并行；消费侧只有真正完成才 ack，失败本机退避重试、永不 nack。
- **LLM 配置持久化 / 模型列表**：人工保存的 `llm_apis` 落 `runtime/llm_apis.json`（文件优先于 `.env`，自动摘除的槽位不落盘）；支持经 `GET {base_url}/models` 拉取上游模型列表。
- **LLM 不可用状态机**：按 HTTP 状态码 / 错误码 / 文案 / `Retry-After` 分类（`PERMANENT` / `SUSPENDED` / `QUOTA_EXHAUSTED` / `RATE_LIMITED` / `TRANSIENT` / `REQUEST` / `OUTPUT_INVALID`），槽位状态 `HEALTHY` / `COOLING` / `QUOTA_WAIT` / `SUSPENDED` / `REMOVED` 各有恢复方式；失败调用同样计耗时与 token；只有「全部槽位被删 / 未配置 LLM」才推送告警。
- **依赖瘦身与容器热更新**：`Dockerfile.mono` 多阶段构建，移除 `datasets` / `modelscope` / `playwright`；源码 bind mount，改代码重启容器即生效。
- **风控对齐与加固**：Web 接口头/参数对齐（`buvid` / `web_location` / `w_rid` 等）、gRPC metadata 还原（9.19.0、`trace_id`、ticket）；TLS/UA 同源、Cookie 持久化、请求头顺序基线、行为节流。
- **代理体系**：Redis 只留池索引、明细回 MySQL；取代理「新鲜度优先」+ 僵尸摘除 + 多镜像源补充；健康度按网段前缀归并（/24、/64），自建出口走专线独占通道 `local_exit_only`。
- **第三方抽奖与推送**：用户池补池/裁剪（`CONFIG.py` 容量 120 / 每轮补 30）；生产库抽奖数据同步脚本 `scripts/database/sync_lottery_from_prod/`；爬虫推送开关落 `runtime/crawler_push_switch.json`，带管理接口与管理页。

### RPA-Browser

- **工作流调度外壳**：`completed_steps` 步骤检查点 + 重启续跑（`resume_on_restart`）+ 资源结果幂等；运行进度 SSE。
- **内容治理**：管理端动作/工作流全量视图 + 下架/封禁 + 站内通知；RPA 资源标签 biz 化（`RPA_TAG = 14`），审核复用 be-message 审核栈。
- **直播**：多观看者并发（帧源级复用 + 观看者独立心跳）、清晰度档位、播放器组件拆分。
- **会话状态 SSE**：`text/event-stream` 推送替代前端轮询。
- **自定义动作图标**：`icon_series` / `icon_id` 字段 + 自动分配与选择器。
- **记录容量上限**：操作日志与资源记录固定行数上限（`action_log_max_rows` / `resource_record_max_rows`）+ 定期清理。

### be-message-service

- **审核状态变更站内通知**：动态、话题、评论、私信、头像、收藏夹封面、举报单、RPA 资源等审核域，在通过/驳回/下架/恢复时统一发站内通知。

### 前端 Vue3

- **个人空间**：`/app/space/:mid` 嵌套路由 + tab 组件拆分；关注/粉丝详情、收藏夹可见性、主页隐私行为记录。
- **Nuxt SSG**：`nuxt generate` 构建期预渲染 + SEO 全家桶。
- **GSC 欺骗性网页整改**：首屏非官方声明、页脚法律链接、免责声明 / 隐私政策页、`author` 标识等，避免被判定为「标识不明的第三方服务」。
- **其余**：热门抽奖分页与第三方动态榜、运行记录与进度/断点恢复展示、工作流输入变量与通知通道开关、浏览器启动排队与调试接口互斥、管理端（RPC 调试 / 等级配额 / 爬虫推送开关 / 反馈管理）、消息红点即时清除、UID 展示口径、工具箱图标与拖拽预览等。

## 2. 保留文档

| 文档 | 保留原因 |
| --- | --- |
| `be-message-统一计划书.md` | 权威计划书，记录当前现状 |
| `be-message-审核状态机OOP重构方案.md` | 阶段三（存量调用迁移、评论/私信/头像/封面审核流水）未落地 |
| `字段名统一为snake_case方案.md` | 待执行 |
| `response-code-design.md` | 业务码 / HTTP 状态规范 |
| `前端部署说明.md` | 部署运维说明 |
