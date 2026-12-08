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

## 5. 云端固定引擎执行流（`prompts/gemini_task_engine.md`）

1. **红线声明与门禁短路**：最高优先级禁止修改 `00_control` 与 `01_inbox`；解析 `TASK.md`，若 `PAUSED` 或 `ACTIVE_ONCE` 已有 `OUT_{task_id}` 产物，立即退出。
2. **输入扫描**：按 `scan_mode` + `exclude_keywords` 定位目标文档，增量无变更则退出。
3. **交叉核对与质量约束**：按 `TASK.md` 正文与关联 Skill 执行跨文档核对、P0/P1/P2 分级、逐条出处溯源；遇到损坏/加密/不可解析/字段缺失强制输出《异常与缺失数据清单》，口径冲突标记「待人工裁决」，严禁脑补或静默丢弃。
4. **防覆盖落盘**：输出精炼对话摘要，并在 `02_outbox` 以 `OUT_{task_id}_YYYY-MM-DD_{类型}` 落盘交付。

## 6. 定时排程与配额管理

Gemini Web Task 定时排程最低粒度为 **1 小时**，账号上限 **15 个并发任务 / 50 个启用排程**（Pro/Ultra）。面向代码设计与方案审核场景，推荐使用：
- **常规巡检（推荐）**：每日 1–3 次固定时间点（如 12:30、18:30、23:30），配合本地 `cron` 在触发前 10 分钟执行 `push`，触发后 30 分钟执行 `pull`。
- **单次专项审核**：将 `status` 设为 `ACTIVE_ONCE` + 新 `task_id`，执行完自动幂等锁死不重跑。
