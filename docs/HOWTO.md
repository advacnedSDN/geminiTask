# Gemini_Bridge 详细使用手册（HOWTO）

本手册带你从零完成环境配置、云端定时任务绑定，并覆盖**文档/方案深审、代码评审、架构设计、纯创作（SVG/HTML）** 4 类高频实战场景的标准操作与排障方法。

---

## 目录
1. [一次性初始化（只需做 1 次）](#1-一次性初始化只需做-1-次)
2. [标准三步日常工作流（0 Token）](#2-标准三步日常工作流0-token)
3. [四大高频实战场景](#3-四大高频实战场景)
4. [全自动无人值守配置（Cron & GitHub Actions）](#4-全自动无人值守配置cron--github-actions)
5. [常见问题与排障清单（FAQ）](#5-常见问题与排障清单faq)

---

## 1. 一次性初始化（只需做 1 次）

### 1.1 克隆项目并安装本地 CLI
```bash
git clone git@github.com:advacnedSDN/geminiTask.git
cd geminiTask

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -e .

# 验证 CLI 安装成功
gemini-bridge --help
```

### 1.2 申请并配置 Google Drive OAuth 2.0 Token（零 Token 脚本必备）

> **四条硬红线**：
> 1. 启用 **Google Drive API**；
> 2. 凭据类型必须选 **OAuth 2.0 Client ID（Desktop app）**，**严禁使用 Service Account** 写个人盘（否则触发 `storageQuotaExceeded`）；
> 3. **OAuth 同意屏幕必须切至 `In Production`（生产环境）**（点击 `PUBLISH APP`，个人自用无需提交审核），否则 Refresh Token **每 7 天过期**；
> 4. Scope 严格保持最小权限 `https://www.googleapis.com/auth/drive.file`。

操作步骤：
1. 在 [Google Cloud Console](https://console.cloud.google.com/) 启用 **Google Drive API**；
2. 进入 `APIs & Services` → `OAuth consent screen`，点击 **PUBLISH APP** 切到 `In Production`；
3. 进入 `Credentials` → `Create Credentials` → `OAuth client ID` → 选择 **Desktop app**，下载 JSON 文件并保存至：
   ```bash
   mkdir -p .secrets
   mv ~/Downloads/client_secret_*.json .secrets/client_secret.json
   ```
4. 执行首次授权并绑定云端三区目录（`My Drive/Gemini_Bridge/{00_control,01_inbox,02_outbox}`）：
   ```bash
   # 如果使用全新的独立 OAuth Client（推荐），用 --create-dedicated 创建并自动回写 config/bridge.yaml
   gemini-bridge init --create-dedicated

   # 如果复用已能访问 config/bridge.yaml 中现有 Folder ID 的同一 OAuth Client，直接运行：
   gemini-bridge init
   ```
5. 成功后 `.secrets/token.json` 会保存长期 Refresh Token（已在 `.gitignore` 中屏蔽，严禁提交到仓库）。

### 1.3 配置 Gemini Web 端固定万能任务（只配 1 次，以后再也不改）
1. 打开 [gemini.google.com](https://gemini.google.com)，在设置中确认两项开关已开启：
   - **Gemini 应用活动记录（Activity / History）**：开启
   - **扩展 / 已关联应用（Apps / Extensions）**：开启并授权 **Google Workspace（Drive / Docs / Sheets）**
2. 模型选择：推荐使用最高档推理模型（**`Pro` / `Thinking`**），尤其在多文档交叉评审与代码设计场景下效果最佳。
3. 在对话或 **Tasks（任务）** 页面发送以下排程 + 固定提示词（固定提示词全文保存在 `prompts/gemini_task_engine.md`）：
   - 开头加上排程要求，例如：
     `请帮我创建一个定时任务，安排在每个小时的第 05 分钟（按北京时间 GMT+8）自动执行以下固定流程：`
   - 紧接完整粘贴 `prompts/gemini_task_engine.md` 中 `---` 之后的全部内容。
4. 创建完成后在 **Scheduled actions / Tasks** 面板核对下次触发时间。

> **4 重短路保护（防空转与防重入）**：
> - `00_control` 无 `TASK.md`（空闲态）→ 安静 `[SKIPPED]`
> - `status: PAUSED` → 安静 `[SKIPPED]`
> - `02_outbox` 已存在 `DONE_{task_id}` / `OUT_{task_id}*` → `ACTIVE_ONCE` 幂等 `[SKIPPED]`
> - `02_outbox` 已存在 60 分钟内的 `LOCK_{task_id}_RUNNING` → 防重入 `[SKIPPED]`
>
> **防上下文污染维护建议**：Gemini Web 同一个定时排程会把历次触发追加到同一对话线程中。固定 Prompt 已通过「无状态隔离红线 + 对话仅输出 ≤ 4 行极简纯回执」把污染降到最低；仍建议**每周或切换完全不同的大项目前，删掉旧定时任务并在新空白对话重新粘贴一次**彻底清零线程历史。对于超关键的重度深审，也可直接新开空白会话手动运行。

---

## 2. 标准三步日常工作流（0 Token）

以后每次执行**任何类型的新任务**，云端 Prompt 一个字都不用改，本地只需循环三步：

```text
Step 1（清场）  ──▶  Step 2（备料 + 推送）  ──▶  [Gemini Web 自动执行]  ──▶  Step 3（拉结果 + 清场）
gemini-bridge clean    gemini-bridge submit         读取 TASK.md & 01_inbox      gemini-bridge collect
                       (或 submit --clean-first)     结果落盘到 02_outbox         导出 .md/.csv 并清空云端三区
```

### 命令速查
```bash
# 查看云端三区当前文件
gemini-bridge status

# Step 1：把云端三区残留移入 Google Drive 回收站（30 天内可恢复）
gemini-bridge clean

# 离线检查 TASK.md 格式与敏感凭据防泄漏（0 网络请求）
gemini-bridge check

# Step 2：合并 Step 1 + Step 2（加 --watch-daemon 推完自动拉起本地 0 Token 每分钟轮询，完成后自动拉回并清场）
gemini-bridge submit --clean-first --watch-daemon

# 独立启动每分钟轮询（监听 LOCK_ 与 DONE_ 标记，默认 60 秒 1 次，超时 2 小时）
gemini-bridge watch --task-id <task_id> --interval 60 --daemon

# Step 3（手动回收）：拉取 02_outbox 全部交付物（自动将 Docs 转 .md、Sheets 转 .csv，自动跳过 LOCK_* 与 DONE_*），
#         随后将云端三区移入回收站恢复空闲态（加 --include-local-inbox 可顺带清空本地 01_inbox）
gemini-bridge collect --include-local-inbox
```

> 所有写/删命令均支持 `--dry-run` 先预演确认，再真正执行。

---

## 3. 四大高频实战场景

### 场景 A：评审指定 Git Commit 的多文件方案修改（如跨文档深审）
1. **准备材料到 `workspace/01_inbox/`**：
   ```bash
   # 提取最近提交的 diff 摘要写入 workspace/01_inbox/RECENT_CHANGES.md
   gemini-bridge prep git-diff --repo /path/to/your/repo --commits 5 --base HEAD~1

   # 将本次涉及的完整方案文档也拷进 workspace/01_inbox/（让云端结合 Diff + 全文交叉核对）
   cp /path/to/your/repo/docs/*.md workspace/01_inbox/
   ```
2. **配置任务单 `workspace/00_control/TASK.md`**：
   ```bash
   cp prompts/task_templates/plan_audit_TASK.md workspace/00_control/TASK.md
   ```
   编辑 `workspace/00_control/TASK.md`：换一个新的 `task_id`（例如 `T20261208_REVIEW_01`），按需微调审查重点。
3. **校验并推送（0 Token）**：
   ```bash
   gemini-bridge submit --clean-first
   ```
4. **收取结果（0 Token）**：等 Gemini Web 跑完后执行 `gemini-bridge collect`，在 `workspace/02_outbox/` 直接查看导出的 `.md` 报告与 `.csv` 问题追踪表。

---

### 场景 B：代码评审（Code Review）或代码架构设计
1. **打包目标源码目录（自动排除 `.git`、`.env`、密钥、大二进制并按模块合并成 Markdown 包）**：
   ```bash
   # 提取最新变更 diff
   gemini-bridge prep git-diff --repo /path/to/your/repo --commits 10

   # 将需要上下文的源码目录聚合到 workspace/01_inbox/src_bundles/
   gemini-bridge prep bundle --source /path/to/your/repo/src --name core_src
   ```
2. **选用对应模板**：
   - 做 Code Review：`cp prompts/task_templates/code_review_TASK.md workspace/00_control/TASK.md`
   - 做架构/代码设计：`cp prompts/task_templates/code_design_TASK.md workspace/00_control/TASK.md`
3. 修改 `task_id` 与本次关注点 → `gemini-bridge submit --clean-first` → 完成后 `gemini-bridge collect`。

---

### 场景 C：纯创作/生成型任务（如 SVG 动画、HTML 原型、脚本，无需输入文件）
1. 清理本地 `workspace/01_inbox/`（或者直接留空，配置 `scan_mode: none` 云端也不会读它）。
2. 复制创作模板或使用**极简 2 行头写法**写 `workspace/00_control/TASK.md`：
   ```markdown
   task_id: T20261208_DEMO_HTML_01
   status: ACTIVE_ONCE

   请生成一个单文件、零外部依赖的 HTML（包含内联 SVG 动画），实现……
   直接将完整源码保存至 02_outbox，命名遵循 OUT_{task_id}_YYYY-MM-DD_demo.html。
   ```
   （完整结构化参考见 `prompts/task_templates/creative_svg_TASK.md`。）
3. 推送与收取：
   ```bash
   gemini-bridge submit --clean-first
   # 云端完成后
   gemini-bridge collect
   ```
   `.html` / `.svg` 等原生文件会原样流式下载到 `workspace/02_outbox/`，直接浏览器打开即可预览。

---

### 场景 D：如何沉淀可复用审查标准（Skill）
当你发现某类方案或代码的评审规则经常复用：
1. 把固定审查清单放入 `workspace/00_control/skills/my_standard.md`（参考 `prompts/skills/plan_audit_skill.md`）；
2. 在 `TASK.md` 顶部填 `skill_ref: "skills/my_standard.md"`；
3. `gemini-bridge submit` 会自动把 `00_control/` 下的 `TASK.md` 和 `skills/` 一并上传，云端会自动加载引用。

---

## 4. 全自动无人值守配置（Cron & GitHub Actions）

### 4.1 本机 Linux / WSL 定时同步（Cron）
参考 `deploy/cron/crontab.example`，在 Gemini Web 排程触发前 10 分钟推、触发后 30 分钟拉：
```bash
crontab -e
# 例如配合每日 12:30 / 22:30 的云端排程：
# 20 12,22 * * * cd /home/administrator/project/geminiTask && /home/administrator/project/geminiTask/.venv/bin/python -m bridge --non-interactive push >> cron_push.log 2>&1
# 0  13,23 * * * cd /home/administrator/project/geminiTask && /home/administrator/project/geminiTask/.venv/bin/python -m bridge --non-interactive pull >> cron_pull.log 2>&1
```

### 4.2 私有 GitHub 仓库 `on: push` 自动推送
1. 将 `deploy/github/gemini-bridge.yml` 复制到你的私有仓库 `.github/workflows/gemini-bridge.yml`；
2. 在私有仓库 `Settings` → `Secrets and variables` → `Actions` 添加 3 个 Secrets：
   - `GOOGLE_OAUTH_CLIENT_ID`
   - `GOOGLE_OAUTH_CLIENT_SECRET`
   - `GOOGLE_OAUTH_REFRESH_TOKEN`
3. 以后每次 `git push` 到 `main`/`develop`，CI 会自动提取 diff、跑安全扫描并原地 Upsert 到云端 `01_inbox/`。

---

## 5. 常见问题与排障清单（FAQ）

| 现象 / 报错 | 原因 | 解决方法 |
| --- | --- | --- |
| `curl: (35) TLS connect error` 或 `oauth2.googleapis.com` 超时 | 终端或 MCP 进程未走通代理 / TUN 节点断连 | 恢复代理/TUN 连通，或在终端设置 `export HTTPS_PROXY=http://127.0.0.1:<端口>` 后重试 |
| `storageQuotaExceeded` | 误使用了 Service Account 往个人 My Drive 写文件 | 改用 OAuth 2.0 Desktop Client（代码已自动拒绝 Service Account JSON） |
| 7 天后报 `invalid_grant` / Token 失效 | Google Cloud OAuth 同意屏幕停留在 `Testing` 状态 | 进 Google Cloud Console → `OAuth consent screen` → 点击 **PUBLISH APP** 切到 `In Production`，重新 `gemini-bridge init` |
| 新建 OAuth Client 后 `init` 看不到旧目录 | `drive.file` 最小权限仅允许访问**本 Client 自建**的目录 | 运行 `gemini-bridge init --create-dedicated` 绑定专属三区目录 |
| 上传被 `[ERROR] 检测到疑似敏感凭据` 阻断 | 待传文件中包含疑似 PAT / API Key / 私钥 / 密码字面量 | 按报错行号检查并脱敏，或将文件加入 `config/.bridgeignore` |
| 云端任务直接返回 `[SKIPPED]` | ① `00_control` 无 `TASK.md`；② `status=PAUSED`；③ `02_outbox` 已有同 `task_id` 的 `OUT_` 产物或 60 分钟内的 `LOCK_` 锁 | 新任务请换新的 `task_id`，或先执行 `gemini-bridge clean` 清理云端三区 |
| 误清了云端文件 | `clean` / `collect` 均采用**移入回收站**而非永久删除 | 打开 Google Drive 网页版「回收站（Trash）」30 天内一键还原 |
| 定时任务切换项目后出现前序内容串味 | Gemini Scheduled Action 会把多次执行追加到同一对话线程 | 确保已使用含红线第 4 条与 ≤4 行纯回执的最新版 `prompts/gemini_task_engine.md`；定期（如每周或切换大项目前）删掉旧定时任务、新开空白会话重建 |
