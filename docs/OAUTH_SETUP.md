# Google Cloud OAuth 2.0 鉴权配置与避坑指南

本项目的零 Token 本地 Python 同步引擎使用 **OAuth 2.0 Refresh Token** 访问个人 Google Drive，严格遵守以下三条红线：

1. **必须使用 OAuth 2.0 Refresh Token（禁止 Service Account 写个人盘）**
   - 个人 Gmail 账号没有企业 Shared Drive 配额，使用 Service Account 直接创建文件会触发 `storageQuotaExceeded`。
2. **OAuth 同意屏幕必须切至 `In Production`（生产环境）**
   - 如果停留在 `Testing`（测试）状态，Refresh Token 每 **7 天** 会强制失效，导致定时任务与 GitHub Actions 静默失败。
   - 切换方式：Google Cloud Console → `APIs & Services` → `OAuth consent screen` → 点击 **PUBLISH APP（发布应用）**。个人自用无需提交 Google 审核，点击发布后即可消除 7 天过期限制。
3. **最小权限 Scope：`https://www.googleapis.com/auth/drive.file`**
   - 该 Scope 将脚本权限严格锁死在「本 OAuth 应用自己创建的目录与文件」内，不暴露你云端硬盘里的其他隐私文件。

---

## 方式 A：首次本地授权（生成 Refresh Token）

1. 在 Google Cloud Console 中启用 **Google Drive API**。
2. 在 `APIs & Services` → `Credentials` 创建 **OAuth Client ID**（应用类型选 **Desktop app**），下载 JSON 保存至：
   ```bash
   mkdir -p .secrets
   mv ~/Downloads/client_secret_*.json .secrets/client_secret.json
   ```
3. 安装依赖并执行初始化（会弹出浏览器完成一次授权，并将 Refresh Token 写入 `.secrets/token.json`）：
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   pip install -e .

   # 检查云端目录并验证 OAuth 权限；若使用全新 OAuth Client，自动创建专属 Gemini_Bridge 三区目录并回写 config/bridge.yaml
   gemini-bridge init
   ```

> **关于 `drive.file` 权限与 MCP 已建目录的说明**：
> - 如果你使用的是**与 `google-drive` MCP 同一个 OAuth Client**，直接复用 `config/bridge.yaml` 中已生成的目录 ID 即可。
> - 如果你为本脚本新建了独立的 `drive.file` OAuth Client，Google 会限制它只能看到**自己创建**的文件夹。此时运行 `gemini-bridge init --create-dedicated`（或当检测不可见时按提示自动创建），脚本会用自己的身份重新创建并绑定目录 ID 到 `config/bridge.yaml`。

---

## 方式 B：GitHub Actions / 无头服务器运行

在本地完成方式 A 授权后，从 `.secrets/token.json` 和 `.secrets/client_secret.json` 提取三个字段，配置为 GitHub Repository Secrets（切勿写入代码或提示词）：

- `GOOGLE_OAUTH_CLIENT_ID`
- `GOOGLE_OAUTH_CLIENT_SECRET`
- `GOOGLE_OAUTH_REFRESH_TOKEN`

脚本会自动优先读取这三个环境变量并刷新 Access Token，实现完全无人值守运行。
