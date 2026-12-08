# 方案设计：本地 0 Token 每分钟轮询回收（`gemini-bridge watch`）与全局 `gemini-bridge` Skill 封装

> **文档状态**：已审批并落地实现（13/13 单元测试通过，全局 Skill 软链已生效）  
> **创建日期**：2026-12-08  
> **适用仓库**：`/home/administrator/project/geminiTask`（`github.com:advacnedSDN/geminiTask`）

---

## 一、背景与方案演进动因

### 1.1 为什么放弃「邮件通知」而改用「本地 Python 轮询任务」？

| 对比维度 | 邮件通知方案（已否决） | 本地 0 Token Python 每分钟轮询（本方案） |
| --- | --- | --- |
| **安全红线** | 需放开云端发邮件权限，或本地配置 Gmail SMTP / `gmail.send` 凭据 | **云端 100% 保持零外发红线**；本地零新增权限（复用现有 `drive.file`） |
| **可靠性** | 依赖 Gemini Web 后台是否允许无确认直发邮件（易降级为草稿） | 100% 确定性 Drive API 文件状态读取，不受网页端发信策略变动影响 |
| **自动化闭环** | 收到邮件后仍需人工回到终端执行 `collect` | 检测到完成标记后**自动拉回本地 `.md`/`.csv`/`.html` 并清空云端三区**，真正全自动闭环 |
| **Token 成本** | 无 | **彻底 0 Token**（纯本地 Python + Drive API 免费查询额度，每分钟仅 1 次 `files.list`） |
| **开发与维护成本** | 需维护发信模板、冷却、App Password/OAuth Scope | 复用到现有 `DriveBridgeSyncer`，代码极轻且完全可单测 |

---

## 二、核心机制：云端三态标记协议（防半拉与防误清）

### 2.1 竞态风险分析
若仅依赖检测 `LOCK_{task_id}_RUNNING` 或 `OUT_{task_id}*` 是否出现，会存在致命竞态：
- Gemini Web 在 `11:09:20` 先创建了 `OUT_xxx_Report`（尚在写入或尚未创建第二份文件 `OUT_xxx_ReviewIssues`）；
- 本地轮询器在 `11:09:30` 看到 `OUT_xxx_Report` 出现便立刻拉取并清空云端三区 → **导致拿到半成品报告、丢失表格并误清现场**！

### 2.2 解决方案：三态原子提交点协议（`LOCK_` → `OUT_` → `DONE_`）

完全遵守「`00_control` / `01_inbox` 严格只读、`02_outbox` 只增不删」的既有铁律，仅通过 `02_outbox/` 中三个命名清晰的文件完成状态同步：

```text
状态 0: PENDING（等待云端定时触发）
  02_outbox/ 中无 LOCK_{task_id}_RUNNING、无 OUT_{task_id}*、无 DONE_{task_id}
      │
      ▼  [Gemini Web 定时排程触发 → 第 3 步先占坑]
状态 1: RUNNING（云端执行中 —— 轮询器严禁提前拉取）
  02_outbox/ 出现 LOCK_{task_id}_RUNNING
  （期间云端依次写入 OUT_{task_id}_YYYY-MM-DD_* 交付物，可能持续 2~15 分钟）
      │
      ▼  [全部交付物落盘完成 → 第 5 步最后落盘提交点]
状态 2: DONE（云端原子提交完成 —— 轮询器立刻自动回收）
  02_outbox/ 出现 DONE_{task_id}
      │
      ▼  [本地 Python watch 自动执行 Step 3]
  1) 流式拉取/导出全部 OUT_{task_id}* 到目标目录（自动跳过 LOCK_* 与 DONE_*）
  2) 核验拉取零异常后，将云端三区（含 LOCK_*、DONE_*、TASK.md、01_inbox/*、02_outbox/*）移入回收站
  3) 输出本地交付物绝对路径 + 写完成状态日志 + 可选桌面通知 → 进程正常退出 (exit 0)
```

### 2.3 兜底防遗漏机制（云端偶发漏写 `DONE_{task_id}` 时）
万一某次云端写完了所有 `OUT_{task_id}*` 但忘记创建 `DONE_{task_id}`：
- 轮询器记录每次扫描到的 `OUT_{task_id}*` 文件集合指纹 `{(file_id, name, modifiedTime, size)}`；
- 当 `OUT_{task_id}*` 非空且指纹**连续 `N` 轮（默认 `stable_polls = 3`，即连续 3 分钟）完全无变化**时，判定为云端已完成落盘（状态 `STABLE_OUT`），触发自动回收；
- 如需严格模式（绝不触发兜底），可通过 `--require-done` 参数关闭兜底窗口。

---

## 三、本地 0 Token Python 轮询任务详细设计（`gemini-bridge watch`）

### 3.1 CLI 命令接口设计

#### 命令 1：独立监听回收 `gemini-bridge watch`
```bash
gemini-bridge watch \
  --task-id T20261208_CODEREVIEW_Q1_3X \   # 可选：省略时自动从 workspace/00_control/TASK.md 读取 task_id
  --interval 60 \                           # 轮询间隔秒数（默认 60 秒 = 每分钟 1 次）
  --timeout 7200 \                          # 总超时秒数（默认 7200 秒 = 2 小时，覆盖每小时定时+长任务）
  --stable-polls 3 \                        # 无 DONE_ 时，OUT_ 连续稳定轮数（默认 3 轮 = 3 分钟）
  --require-done \                          # 可选：严格等待 DONE_{task_id}，禁用稳定窗口兜底
  --out-dir /path/to/target_dir \           # 可选：结果落盘目录（默认 workspace/02_outbox/）
  --no-clean \                              # 可选：只拉回结果，不清理云端三区
  --include-local-inbox \                   # 可选：回收后顺带清空本地 workspace/01_inbox/
  --daemon                                  # 可选：后台守护运行，立即返回 PID 与日志路径，不阻塞终端/对话
```

#### 命令 2：投递并自动拉起轮询 `gemini-bridge submit --clean-first --watch`
在现有 `submit` 命令上增加：
- `--watch`：上传成功后自动进入轮询（前台等待或配合 `--watch-daemon` 直接后台拉起独立 Python 进程并立刻返回）；
- `--out-dir`：透传给后台 `watch` 进程的最终落盘目录（支持跨项目回流到目标业务仓库！）。

### 3.2 状态机与健壮性细节

1. **单次轮询检查函数 `DriveBridgeSyncer.inspect_task_outbox_state(task_id)`**：
   - 仅调用 1 次 `list_folder(outbox_folder_id)`（极轻量 API 调用）；
   - 分类识别：
     - `lock_files`：名称匹配 `LOCK_{task_id}_RUNNING`（或 `LOCK_{task_id}*`）
     - `done_files`：名称匹配 `DONE_{task_id}`（或 `DONE_{task_id}*`）
     - `out_files`：名称以 `OUT_{task_id}` 开头的文件列表
   - 返回结构化快照 `TaskOutboxSnapshot(state, lock_files, done_files, out_files, fingerprint)`。
2. **网络瞬时抖动容错（不轻易崩溃退出）**：
   - 单次 `list_folder` 若遇网络超时/代理瞬断/HTTP 5xx，**不立即终止轮询**，打印带时间戳告警日志并在下个周期（60s 后）自动重试；
   - 仅当连续失败超过阈值（如连续 10 次 = 10 分钟持续断网）才返回非 0 退出码告警。
3. **单任务防重复 Watcher（本地 PID 文件锁）**：
   - 在 `.bridge_watch_{task_id}.pid`（或 `logs/watch_{task_id}.log`）记录后台进程信息（加入 `.gitignore`），防止同一 `task_id` 被意外拉起多个重复轮询进程。
4. **完成后通知与日志可观测性**：
   - 日志实时带时间戳刷新（`flush=True`），输出到 `workspace/logs/watch_{task_id}.log`：
     - `[11:02:00] [PENDING] task_id=... 等待云端触发 (elapsed=60s)`
     - `[11:05:12] [RUNNING] 检测到 LOCK_{task_id}_RUNNING，云端执行中...`
     - `[11:11:12] [DONE] 检测到 DONE_{task_id}，开始拉取 2 份交付物...`
     - `[11:11:16] [COLLECTED] 已导出至 /abs/path/... 并清理云端三区 (9 项移入回收站)`
   - 若系统存在桌面通知命令 `notify-send`（Linux 桌面环境），可选尝试发送一条非阻塞桌面弹窗通知（失败静默忽略，兼容无头服务器）。
5. **拉取过滤同步升级**：
   - `pull_outbox()` 同时跳过 `LOCK_*` **和** `DONE_*` 标记文件（仅下载真正的 `OUT_*` 交付物）；
   - `clean_all_remote_zones()` 清理 `02_outbox/` 时将 `LOCK_*`、`DONE_*`、`OUT_*` 全部移入回收站，恢复 100% 干净空闲态。

### 3.3 退出码约定（便于脚本与 Skill 判定）

| 退出码 | 含义 |
| --- | --- |
| `0` | 任务完成并成功拉回结果（且按配置完成云端清场） |
| `1` | 参数/配置/鉴权/拉取写入错误（**不清理云端**，保护现场） |
| `3` | 等待超时（超过 `--timeout` 仍未完成；**不清理云端**） |
| `4` | 连续网络异常超限中止（**不清理云端**） |

---

## 四、云端固定提示词对齐修订（`prompts/gemini_task_engine.md`）

1. **保持安全红线不变**：严禁修改 `00_control` / `01_inbox`，**严禁对外发邮件**。
2. **第 2 步门禁**：同时检测 `DONE_{task_id}` / `OUT_{task_id}*`（防重跑）与 60 分钟内 `LOCK_{task_id}_RUNNING`（防并发重入）。
3. **第 5 步落盘提交点**：
   - 强调 Google 表格必须把表头和数据行写入**首张工作表**（根治空表问题）；
   - **全部交付物落盘完毕后的最后一步**，在 `02_outbox/` 创建 `DONE_{task_id}` 完成哨兵文件。

> 注：用户后续只需将最新版 `prompts/gemini_task_engine.md` 更新到 Gemini Web 的定时排程任务中一次即可。

---

## 五、全局 `gemini-bridge` Skill 封装方案

将整套「**发任务（Step 1+2）+ 后台拉起 0 Token Python 轮询回收（Step 3 自动闭环）**」封装为一个全局可复用的 Antigravity Skill，让用户在**任意代码仓库（如 `~/agents`、`printer-soc` 等）**都能直接一句话调用。

### 5.1 单真源 + 全局软链布局
- **Git 真源路径**：`/home/administrator/project/geminiTask/.agents/skills/gemini-bridge/`
- **本机全局生效路径**：`~/.gemini/config/skills/gemini-bridge` → 软链指向上方真源目录

### 5.2 Skill 目录结构（渐进式披露，平时零上下文负担）
```text
.agents/skills/gemini-bridge/
├── SKILL.md                       # 精炼入口：触发条件 + 投递/轮询回收/查状态 3 条标准路径 + 安全红线
├── scripts/
│   └── stage_git_review.py        # 跨仓库零 Token 备料脚本：在任意 git repo 按 commit/分支生成 Diff + 模块源码 .md 包
├── resources/                     # 4 套严格对齐 gemini_task_engine.md（含 DONE_ 与表头规则）的 TASK.md 模板
│   ├── commit_plan_review.md
│   ├── code_review.md
│   ├── arch_design.md
│   └── creative_artifact.md
└── references/
    └── engine_contract.md         # 6 步引擎逐条对齐表、三态标记协议与目录 ID 说明
```

### 5.3 Skill 执行流（跨任意项目调用时）
1. **用户在任意项目目录发起任务**（如：“用 gemini-bridge 审一下最近 3 次提交”）：
   - Skill 调用 `scripts/stage_git_review.py` 在当前项目离线抽取 Diff + 模块源码包到 `geminiTask/workspace/01_inbox/`；
   - 按模板生成 `geminiTask/workspace/00_control/TASK.md` 并执行 `bridge check`（强制 0 敏感凭据校验）；
   - 上传方式自适应：
     - **已配置 `.secrets/token.json`**：直接调用零 Token `gemini-bridge submit --clean-first --watch-daemon --out-dir <目标目录>`（推完立刻后台拉起每分钟轮询进程，**0 Token 自动收结果 + 自动清场**，当前对话秒级结束不阻塞！）；
     - **暂未配置本地 OAuth（仅连着 `google-drive` MCP）**：走 MCP 流式 `uploadFile(localPath=...)` 清场并上传，提示用户待 OAuth 配好后即可启用零 Token 后台 `watch`（或随时一句话让 Skill 走 MCP 手动回收）。

---

## 六、修改范围与预算（Diff Budget）

| 文件路径 | 操作 | 核心变更 |
| --- | --- | --- |
| `prompts/gemini_task_engine.md` | 已更新草稿 | 第 2/5/6 步增加 `DONE_{task_id}` 完成哨兵与 Google Sheet 首张工作表必填要求 |
| `docs/DESIGN.md` & `AGENTS.md` | 已更新草稿 | 同步三态标记协议与 `gemini-bridge watch` 方案 |
| `src/bridge/drive_sync.py` | 待审批修改 | `pull_outbox` 跳过 `DONE_*`；新增 `TaskOutboxSnapshot`、`inspect_task_outbox_state()`、`watch_and_collect()` |
| `src/bridge/cli.py` | 待审批修改 | 新增 `watch` 子命令（含 `--daemon` 后台拉起与 PID/日志管理），给 `submit` 增加 `--watch` / `--watch-daemon` / `--out-dir` |
| `.gitignore` | 待审批修改 | 忽略 `workspace/logs/` 与 `.bridge_watch_*.pid` |
| `tests/test_bridge.py` | 待审批修改 | 新增 4 组 `watch` 状态机测试（`PENDING→RUNNING→DONE`、半落盘不提前拉、无 `DONE_` 稳定窗口兜底、超时/连续报错不清理云端） |
| `README.md` & `docs/HOWTO.md` | 待审批修改 | 补充 `watch` 与 `submit --watch-daemon` 用法 |
| `.agents/skills/gemini-bridge/*` | 待审批新增 | 创建完整 Skill 目录并建立 `~/.gemini/config/skills/gemini-bridge` 全局软链 |

---

## 七、测试与验收标准

1. **自动化单测全通过（`python3 -m unittest discover -s tests -v`）**：
   - 原有 10 项测试全部保持通过；
   - 新增测试验证：
     - 仅有 `LOCK_{task_id}_RUNNING` 时持续等待、绝不提前拉取；
     - 出现 `LOCK_` + 1 份 `OUT_` 但尚无 `DONE_` 且未满稳定轮数时，绝不提前拉取；
     - 出现 `DONE_{task_id}` 时立刻自动导出全部 `OUT_*`（自动跳过 `LOCK_*` 与 `DONE_*`），并将云端三区全部移入回收站；
     - 无 `DONE_` 时连续 `stable_polls` 轮指纹不变触发兜底回收；
     - 超时（exit 3）或拉取抛异常（exit 1）时**绝不清理云端三区**。
2. **CLI 冒烟校验**：`gemini-bridge watch --help`、`gemini-bridge submit --help` 参数完整可用。
3. **Skill 校验**：`~/.gemini/config/skills/gemini-bridge/SKILL.md` 软链有效、frontmatter 合法、`scripts/stage_git_review.py` 在真实仓库（`repos/printer-soc`）离线试跑通过。

---

## 八、待你审批确认的 2 个小项

审阅本方案后，请回复批准并顺便确认以下 2 个默认选项是否符合你的习惯：
1. **Skill 回收结果的默认落盘目录**：默认统一存到 `geminiTask/workspace/02_outbox/`（支持每次按需指定 `--out-dir` 落回当前项目），还是默认直接落到当前项目下的 `./gemini_reviews/`？
2. **本次审批执行范围**：是一次性把 **「Python `watch` 轮询引擎 + 全局 `gemini-bridge` Skill」全部落地**，还是先只落 **Python `watch` 轮询引擎**？
