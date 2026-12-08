# Gemini_Bridge 云端引擎 6 步契约与三态协议参考

## 1. 云端引擎固定 6 步流（`prompts/gemini_task_engine.md`）

| 步骤 | 云端行为 | `TASK.md` / 本地侧对应要求 |
| --- | --- | --- |
| 第 1 步 | 读 `00_control/TASK.md`，无文件返回 `[SKIPPED] 当前无待执行任务` | 文件名固定为 `TASK.md` |
| 第 2 步 | 解析顶部 `task_id` 与 `status`；校验 `PAUSED`、`DONE_{task_id}`/`OUT_{task_id}*` 及 60 分钟内 `LOCK_{task_id}_RUNNING` | 每次新任务必须唯一 `task_id`（`[A-Za-z0-9_-]`），单次任务用 `ACTIVE_ONCE` |
| 第 3 步 | 读 `01_inbox/` 前先在 `02_outbox/` 建 `LOCK_{task_id}_RUNNING` | 本地 `watch` 见到 `LOCK_` 判定为 `RUNNING`，绝不提前拉取 |
| 第 4 步 | 完全按 `TASK.md` 正文决定是否读 `01_inbox/`、读什么、怎么分析/创作 | **所有关键规则必须显式写在正文**，不能只塞在 YAML 里 |
| 第 5 步 | 所有产物以 `OUT_{task_id}_YYYY-MM-DD_` 落盘 `02_outbox/`；表格写满首张工作表；**最后建 `DONE_{task_id}`** | 正文显式写出全部交付物精确命名与表格首行表头（强调写满首张工作表） |
| 第 6 步 | 对话仅输出 ≤ 4 行极简纯回执（`status`/`task_id`/`files`），严禁在聊天框打印业务细节防污染线程 | 全部报告详情、代码与摘要必须要求写入 `02_outbox/` 文件，切勿要求云端在对话框长篇回复 |

## 1.1 防跨任务上下文污染红线
- 云端引擎红线第 4 条已锁死**无状态与目录硬隔离**：忽略同线程历史轮次、忽略跨会话记忆、严禁搜索或读取 `My Drive/Gemini_Bridge/` 目录之外的任何云盘文件。
- 定时排程长期运行建议每周或切换大项目前删旧建新清零线程历史；超关键重度深审可新开空白对话手动触发。

## 2. 本地 0 Token `watch` 自动回收状态机

- `PENDING`：无 `LOCK_`、无 `OUT_`、无 `DONE_` → 继续每 60s 轮询。
- `RUNNING`：出现 `LOCK_{task_id}_RUNNING`（或 `OUT_` 尚未稳定且无 `DONE_`） → 持续等待。
- `DONE`：出现 `DONE_{task_id}`（或非严格模式下 `OUT_` 连续 3 轮指纹不变） → 自动 `pull_outbox`（跳过 `LOCK_*`/`DONE_*`）→ 零异常后将云端三区移入回收站。
- 超时（exit `3`）或连续网络失败（exit `4`）或拉取抛异常（exit `1`）→ **绝不清理云端三区**。

## 3. 路径与云端目录配置

- 云端根目录及三区 Folder ID 唯一真源：`/home/administrator/project/geminiTask/config/bridge.yaml`
- 本地 OAuth 凭据路径：`.secrets/client_secret.json` + `.secrets/token.json`（或环境变量 `GOOGLE_OAUTH_CLIENT_ID` / `GOOGLE_OAUTH_CLIENT_SECRET` / `GOOGLE_OAUTH_REFRESH_TOKEN`）
