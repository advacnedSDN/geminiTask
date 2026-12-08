# Gemini_Bridge 架构与功能设计文档（方案 A：零 Token 本地脚本 + MCP 辅助）

## 0. 核心原则：合理、合规使用 Gemini Web 侧 AI 能力

本方案的根本目的，是在完全遵守平台规范的前提下，以最高工程性价比发挥 **Gemini Web Task** 的长上下文深度推理与原生文档交付能力：

- **合规性原则（100% 官方原生路径）**：
  - 严禁使用任何网页模拟自动化、非公开接口逆向或规避平台限制的手段。
  - 全部链路仅依赖官方 **Google Drive API（OAuth 2.0 `drive.file` 最小权限）** 与 **Gemini Web Task 原生 Google Drive 集成**。
  - 上传前强制执行本地路径黑名单与敏感凭据扫描；云端严守 `00_control`/`01_inbox` 只读隔离，所有涉及外部提交的操作保持人工确认。
- **合理性原则（算力与配额节制）**：
  - **本地脚本 0 Token**：确定性的预处理（`git diff` 摘要、源码去噪聚合）、安全校验、Upsert 上传与 `.md`/`.csv` 结果导出均由本地 Python 脚本完成，不消耗 LLM Token。
  - **云端零空转**：通过 `PAUSED` 开关、`ACTIVE_ONCE` 幂等去重以及 `incremental` 增量时间戳保护，避免无效轮询，在官方排程与并发上限（1 小时最低粒度 / 15 并发 / 50 排程）内稳健运行。
  - **聚焦高价值任务**：将 Gemini Web 侧推理算力集中在代码架构设计、跨文档方案交叉深审与问题分级溯源等核心脑力环节。

## 1. 设计目标

以 **Google 云端硬盘（My Drive）** 为读写隔离中转站，将本地工作区 / 私有 GitHub 仓库与 **Gemini Web 任务（Task）模式** 解耦连接，面向**代码架构设计、技术方案深审、跨文档交叉核对**等场景，实现「本地改配置 → 零 Token 脚本预处理与上传 → 云端自动运行 → 零 Token 脚本拉回本地 Markdown/CSV」的无人值守闭环。

## 2. 职责分离与省 Token 策略

| 环节 | 执行载体 | Token 成本 | 说明 |
| --- | --- | --- | --- |
| 编写/调整 `TASK.md` 与审查 Skill | 人工或按需 LLM | 极低 | 仅在需要梳理审查目标时介入 |
| 安全过滤、Git diff 摘要、碎片源码合并 | 本地 Python 脚本 | **0** | 纯本地规则与 Git 命令 |
| 上传 `00_control` & `01_inbox`（Upsert） | 本地 Python 脚本 / GitHub Actions | **0** | Drive API `files.update` 原地覆盖 |
| 跨文档深审、分级溯源、结果落盘 | Gemini Web Task | Web 订阅额度 | 固化引擎提示词 + 动态 `TASK.md` |
| 拉取 `02_outbox` 并转为 `.md`/`.csv` | 本地 Python 脚本 | **0** | Drive API `files.export_media` |
| 一次性目录初始化 / 临时云端查验 | `google-drive` MCP | 极低 | 仅交互辅助，不负责日常批量搬运 |

## 3. 云端三区物理隔离（My Drive/Gemini_Bridge）

目录必须位于 `My Drive` 根目录（严禁放在桌面端“计算机”备份区，防止漏扫）：

| 目录 | 云端 Folder ID | 本地脚本权限 | Gemini 权限 | 核心职责 |
| --- | --- | --- | --- | --- |
| `00_control` | `1QVqn6ioyx-luI2zJIKPRtRU1C4gvGCHl` | 读写（Upsert） | **严格只读** | 存放 `TASK.md` 及可选审查 Skill |
| `01_inbox` | `1-Po6BT8-LwRe3aDLuYzdVBJXonJ3-VVj` | 写入（Upsert） | **严格只读** | 存放设计文档、变更摘要 `RECENT_CHANGES.md`、合并源码包 |
| `02_outbox` | `1ke_sw-Fof9grYWHwmIilnTlYB2GusNyw` | 只读导出 | **写入** | 专供 Gemini 按防覆盖命名输出报告与问题追踪表 |

## 4. 动态控制协议（`00_control/TASK.md`）

通过 YAML Frontmatter 遥控云端引擎，正文定义本次审核/设计指令：

- **`status` 开关**：
  - `PAUSED`：云端一键短路跳过。
  - `ACTIVE_ONCE`：单次加塞任务；云端检查 `02_outbox` 若已存在 `OUT_{task_id}*` 则幂等短路退出。
  - `ACTIVE_RECURRING`：周期巡检模式。
- **`scan_mode` 扫描范围**：
  - `incremental`：结合 `lookback_days` 增量扫描，周期内无更新则跳过。
  - `full`：全量扫描 `01_inbox`。
  - `specific`：仅扫描 `target_files` 指定文件清单。
  - `exclude_keywords`：排除归档、备份等干扰文件。
- **`outputs` 交付物配置**：按需启用 `google_doc`（深审报告）与 `google_sheet`（P0/P1/P2 问题追踪表）。

## 5. 云端固定引擎执行流与三态标记协议（`prompts/gemini_task_engine.md`）

1. **红线声明与门禁短路**：最高优先级禁止修改 `00_control` 与 `01_inbox`；严禁对外发邮件；解析 `TASK.md`，若无文件、`PAUSED`、`ACTIVE_ONCE` 已有 `DONE_{task_id}` / `OUT_{task_id}*` 或 60 分钟内存在 `LOCK_{task_id}_RUNNING`，立即短路退出。
2. **占坑加锁（`RUNNING`）**：读取 `01_inbox` 前先在 `02_outbox/` 创建 `LOCK_{task_id}_RUNNING`。
3. **执行与全量落盘**：完全按 `TASK.md` 正文执行分析或创作，所有交付物以 `OUT_{task_id}_YYYY-MM-DD_{类型}` 落盘至 `02_outbox/`（Google 表格需写入首张工作表，严禁留空）。
4. **原子完成提交点（`DONE`）**：待全部 `OUT_*` 文件写入完毕后，在 `02_outbox/` 创建 `DONE_{task_id}` 完成哨兵文件，供本地轮询器精确判定任务完成（杜绝写一半被提前拉走清场的竞态）。

## 6. 定时排程与本地零 Token 自动回收（`gemini-bridge watch`）

Gemini Web Task 定时排程最低粒度为 **1 小时**，账号上限 **15 个并发任务 / 50 个启用排程**（Pro/Ultra）。

- **云端侧（低频合规排程）**：仅保留 1 个常规排程（如每小时 `:05` 或每天 1–3 次），空闲期与防重入全部 `[SKIPPED]`。
- **本地侧（零 Token 每分钟轮询自动回收，无需邮件通知）**：
  - 提交任务后，本地拉起 `gemini-bridge watch --task-id <id> --interval 60`（或 `gemini-bridge submit --clean-first --watch`），**完全 0 Token、不占 LLM 对话**；
  - 每 60 秒经 Drive API 轻查 `02_outbox/` 中的 `LOCK_{task_id}_RUNNING` 与 `DONE_{task_id}` 标记：
    - 仅见 `LOCK_*` → 持续等待（绝不提前拉取）；
    - 检测到 `DONE_{task_id}`（或兜底模式下 `OUT_{task_id}*` 连续 3 轮无变更）→ 自动执行 `collect` 导出 `.md`/`.csv`/原始文件到本地（自动跳过 `LOCK_*`/`DONE_*`），并将云端三区移入回收站恢复空闲态。
