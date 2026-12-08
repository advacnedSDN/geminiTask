# Gemini_Bridge（零 Token 本地桥接引擎）

以 Google Drive 三区隔离（`00_control` / `01_inbox` / `02_outbox`）连接本地代码/方案仓库与 **Gemini Web Task**，面向**代码架构设计、技术方案深审、跨文档交叉核对**场景。

- **0 Token 搬运**：上传 `TASK.md`、预处理与上传材料、下载并导出云端报告为 `.md`/`.csv` 全部由本地 Python 脚本完成。
- **读写硬隔离**：云端固定引擎严格禁止改动 `00_control` 与 `01_inbox`，仅写入 `02_outbox`。
- **安全防泄漏**：上传前自动执行路径黑名单（`.bridgeignore`）+ 敏感密钥/凭据正则扫描，命中即阻断。

> 完整端到端实战操作、4 大场景示例与排障手册请直接查阅：**[`docs/HOWTO.md`](docs/HOWTO.md)**。

## 目录结构

```text
geminiTask/
├── config/          # bridge.yaml 主配置、.bridgeignore 安全黑名单、.env.example
├── prompts/         # Gemini Web Task 固定引擎提示词 + 可复用设计/方案审核 Skill
├── workspace/       # 本地三区映射 (00_control / 01_inbox / 02_outbox)
├── samples/         # Phase 0 最小冒烟验证样本（含正常文档、口径冲突、缺损附录）
├── src/bridge/      # 零 Token Python CLI（check / prep / init / clean / submit / watch / collect / push / pull）
├── deploy/          # 本地 cron 样例 & GitHub Actions 私有库自动推送模板
├── docs/            # 详细使用手册 (HOWTO.md)、架构设计 (DESIGN.md) & OAuth 指南 (OAUTH_SETUP.md)
└── tests/           # 单元测试（校验解析器、安全扫描、预处理与 Upsert/Export 逻辑）
```

## Google Drive Token 申请与鉴权要求

本地零 Token 同步脚本需要访问你的 Google Drive（写入 `00_control`/`01_inbox`、读取并导出 `02_outbox`），申请与配置 Token 时**必须满足以下 4 项要求**：

| 要求项 | 强制规格 | 原因与避坑点 |
| --- | --- | --- |
| **1. 启用 API** | Google Cloud 项目启用 **Google Drive API** | 未启用会导致接口报 403 |
| **2. 凭据类型** | **OAuth 2.0 Client ID（Desktop app）+ Refresh Token** | **严禁使用 Service Account 写个人盘**（无共享盘配额，会触发 `storageQuotaExceeded`，代码也会主动拦截） |
| **3. 同意屏幕状态** | 必须切换至 **`In Production`（生产环境）** | 停留在 `Testing` 模式时，Refresh Token **每 7 天自动过期**；个人自用点击 `PUBLISH APP` 即可，无需提交审核 |
| **4. 最小权限 Scope** | 仅申请 `https://www.googleapis.com/auth/drive.file` | 将脚本权限锁死在本 OAuth 应用自建的 `Gemini_Bridge` 目录内，不读取你云盘里的其他隐私文件 |

### 获取与注入方式

- **本地运行（首次生成长期 Refresh Token）**：
  1. 在 Google Cloud Console → `APIs & Services` → `Credentials` 创建 **OAuth Client ID（Desktop app）** 并下载 JSON；
  2. 保存至 `.secrets/client_secret.json`（`.secrets/` 已在 `.gitignore` 中屏蔽，严禁入库）；
  3. 运行 `gemini-bridge init` 完成一次浏览器授权，自动生成 `.secrets/token.json`：
     - 若与 `google-drive` MCP 共用同一 OAuth Client：直接复用 `config/bridge.yaml` 现有目录 ID；
     - 若新建了独立的 `drive.file` OAuth Client：运行 `gemini-bridge init --create-dedicated`，自动用该 Client 创建并绑定专属 `Gemini_Bridge` 目录 ID。
- **GitHub Actions / 无头服务器运行**：
  - 将本地授权得到的以下 3 个字段配置到环境变量或 Repository Secrets（严禁写入代码或提示词）：
    - `GOOGLE_OAUTH_CLIENT_ID`
    - `GOOGLE_OAUTH_CLIENT_SECRET`
    - `GOOGLE_OAUTH_REFRESH_TOKEN`
- 详细图文级操作步骤见 [`docs/OAUTH_SETUP.md`](docs/OAUTH_SETUP.md)。

## 快速开始

### 1. 安装环境
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -e .
```

### 2. 本地校验与材料预处理（无需联网，0 Token）
```bash
# 校验 TASK.md 格式，并扫描 00_control & 01_inbox 是否存在敏感凭据或违禁文件
gemini-bridge check

# 将当前或指定 Git 仓库的最近变更提取为 RECENT_CHANGES.md 放入 01_inbox
gemini-bridge prep git-diff --repo /path/to/your/repo --commits 10

# 将指定源码/设计文档目录按模块聚合打包到 01_inbox/src_bundles/（自动过滤敏感文件）
gemini-bridge prep bundle --source /path/to/your/repo/src --name core_module

# 或先拷贝最小验证样本到 01_inbox 进行 Phase 0 冒烟测试
gemini-bridge prep load-samples
```

### 3. 标准三步任务生命周期（0 Token）
按 [`docs/OAUTH_SETUP.md`](docs/OAUTH_SETUP.md) 放入 `.secrets/client_secret.json`（确保 OAuth 同意屏幕已设为 **In Production**）并执行一次 `gemini-bridge init` 后，日常每次任务只需标准三步：

```bash
# Step 1：清理云端三区残留（移入回收站，30 天内可找回），确保新任务环境干净
gemini-bridge clean

# Step 2：校验 TASK.md 与安全扫描后上传任务与材料（加 --watch-daemon 可顺手拉起每分钟 0 Token 后台轮询自动回收）
gemini-bridge submit --clean-first --watch-daemon

# （云端 Gemini Web Task 自动执行：建 LOCK_ → 写 OUT_* → 建 DONE_；后台 watch 检测到后自动拉回并清场）

# Step 3（手动回收或独立启动轮询）：
gemini-bridge watch --task-id <task_id> --interval 60 --daemon
gemini-bridge collect
```

> 底层原子命令同样保留：`gemini-bridge push`、`gemini-bridge pull`、`gemini-bridge status`（全部支持 `--dry-run` 预演）。

### 4. 配置 Gemini Web Task
将 [`prompts/gemini_task_engine.md`](prompts/gemini_task_engine.md) 中的极简万能固定 Prompt 一次性粘贴至 Gemini Web Task 并配置定时排程（如每天 1–3 次或每小时 `:05`）。以后切换任何任务（评文档、评代码、画 SVG 等）均无需修改 Web 端提示词，只需更新本地 [`workspace/00_control/TASK.md`](workspace/00_control/TASK.md) 并执行 `gemini-bridge submit --clean-first` → `gemini-bridge collect`。
