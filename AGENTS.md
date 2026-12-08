# AGENTS.md — Gemini_Bridge AI 任务卡生成与操作规范

本文件面向在本仓库协作的 **AI 代理（Antigravity / Codex / Claude Code 等）**，定义如何为用户**自动生成与 `prompts/gemini_task_engine.md` 严格对齐的 `workspace/00_control/TASK.md` 任务卡**、准备 `01_inbox` 材料，以及按标准三步流与 Google Drive / Gemini Web Task 协同。

---

## 一、核心原则（AI 必须严格遵守）

1. **云端引擎固定不变，一切靠 `TASK.md` 驱动**：
   - 严禁修改 Gemini Web 端固定万能提示词（`prompts/gemini_task_engine.md`）；**所有任务差异必须全部通过 `workspace/00_control/TASK.md` 与 `workspace/01_inbox/` 表达**。
   - **搬运零/极低 Token**：材料预处理（`git diff`、源码聚合）、安全扫描、上传与下载优先使用本地零 Token CLI（`gemini-bridge`）；若使用 `google-drive` MCP 传输，必须走按路径流式传输的 `uploadFile(localPath=...)` / `downloadFile(localPath=...)`，**禁止把大文件全文塞进对话上下文中转**。
2. **三区读写硬隔离**：
   - 云端目录：`My Drive/Gemini_Bridge/`（Folder ID 见 `config/bridge.yaml`）。
   - `00_control/`：本地/Agent 写，Gemini Web **严格只读**。
   - `01_inbox/`：本地/Agent 写，Gemini Web **严格只读**。
   - `02_outbox/`：Gemini Web 写，本地/Agent 只读拉取与清理。
3. **严防隐私与敏感信息泄漏**：
   - 任何文件上云前**必须先执行 `PYTHONPATH=src python3 -m bridge check`**（或 `gemini-bridge check`），确保 0 敏感凭据（`.env`、私钥、PAT、Token、密码）且 `TASK.md` 校验通过。
   - `workspace/00_control/TASK.md`、`workspace/01_inbox/*`、`workspace/02_outbox/*`、`.secrets/` 均已在 `.gitignore` 排除，**严禁 `git add -f` 提交到本仓库**。

---

## 二、`TASK.md` 与 `prompts/gemini_task_engine.md` 的严格对应关系

AI 生成任务卡前，必须先核对 `prompts/gemini_task_engine.md` 的 6 步固定执行流，确保 `TASK.md` **逐条精准对接、不依赖云端未定义的隐式字段**：

| `prompts/gemini_task_engine.md` 固定流程 | `TASK.md` 必须对应的位置与写法 | 避坑红线 |
| --- | --- | --- |
| **第 1 步**：读取 `00_control/TASK.md`（无文件则返回 `[SKIPPED] 当前无待执行任务`） | 文件名固定为 `TASK.md`，放入 `00_control/` | 不要改名为其他文件名 |
| **第 2 步（门禁与防重入）**：读取顶部 `task_id` 与 `status`；校验 `PAUSED`、`DONE_{task_id}`/`OUT_{task_id}*` 及 60 分钟内 `LOCK_{task_id}_RUNNING` | **顶部必须显式提供 `task_id` 与 `status`**（支持 YAML `---` 或最简 2 行 `task_id:` / `status:`） | `task_id` 每次新任务必须唯一，仅含 `A-Za-z0-9_-`；单次任务一律 `status: ACTIVE_ONCE` |
| **第 3 步（占坑加锁）**：读 `01_inbox/` 前先在 `02_outbox/` 建 `LOCK_{task_id}_RUNNING` | 无需在 `TASK.md` 重复写加锁逻辑，由引擎自动完成 | 严禁在 `TASK.md` 里指令云端删除历史文件或修改 `00_control`/`01_inbox` |
| **第 4 步（执行正文要求）**：“是否需要读取 `01_inbox/`、读哪些文件、扮演什么角色、怎么分析或创作、交付什么格式，全部以 `TASK.md` 里的要求为准” | **必须在 `TASK.md` 正文显式写清**：<br>1) 是否读取 `01_inbox/`（不需要则明写「**本次无需读取 `01_inbox/`**」；需要则逐一列出文件名与用途）；<br>2) 角色、分析/创作步骤与审查维度；<br>3) 若引用了 `00_control/skills/` 下的规范文档，也在正文明确点名让其读取 | **绝不能只把规则塞在 YAML 元数据（如 `scan_mode: none` / `exclude_keywords`）里而不在正文写明**——因为极简引擎第 4 步只按正文语义执行！ |
| **第 5 步（落盘 `02_outbox/` + `DONE_` 哨兵）**：文件名统一以 `OUT_{task_id}_YYYY-MM-DD_` 开头防覆盖；表格写满首张工作表；全部交付物落盘后最后建 `DONE_{task_id}` | **必须在 `TASK.md` 正文明确写出**：<br>1) 每个交付物的类型（Google 文档 / Google 表格 / `.html`/`.svg` 原始文件）；<br>2) **带 `OUT_{task_id}_YYYY-MM-DD_` 前缀的精确文件名**；<br>3) 文档必备章节 / 表格固定首行表头（**并强调写入首张工作表，切勿留空表**） / 原始文件的降级代码块兜底要求 | 若没强调写入首张工作表，云端可能只建空表；所有产出都必须遵守 `OUT_{task_id}_YYYY-MM-DD_` 前缀 |
| **第 6 步（极简 ≤ 4 行纯回执，防上下文污染）**：仅输出 `status`、`task_id` 与 `OUT_` 文件名列表，严禁在对话框展开业务细节 | 所有分析结论、问题详述与摘要必须要求写入 `02_outbox/` 交付文件内 | 严禁在 `TASK.md` 里指令云端在对话框打印长篇报告或代码（会残留在定时线程里污染下个任务） |

### 顶部元数据校验兼容（对齐 `src/bridge/task_parser.py`）
- **极简写法（纯创作/轻量任务推荐）**：顶部仅写 2 行 `task_id: ...` 与 `status: ACTIVE_ONCE`，空一行后直接写正文（完全对齐 `gemini_task_engine.md` 第 2 步，且直接通过 `task_parser.py` 校验）。
- **完整 YAML 写法（复杂评审/自动化任务推荐）**：使用 `---` 包裹 `task_id`、`status` 及可选的 `scan_mode`、`outputs` 等结构化字段（供本地脚本记录/检索），但**所有关键行为必须在 `---` 下方正文用自然语言复述清楚**。

---

## 三、标准三步任务生命周期（AI 执行 SOP）

当用户要求“生成一个新任务并推上去”或“拉回结果”时，严格按以下三步执行：

1. **Step 1 — 清场（确保新任务环境干净）**
   - 将云端 `00_control`、`01_inbox`、`02_outbox` 中的历史旧文件移入 **Google Drive 回收站（Trash）**（30 天可恢复，严禁永久硬删）；
   - 按需清理本地 `workspace/01_inbox/`（保留 `.gitkeep`）。
   - CLI：`gemini-bridge clean [--include-local-inbox]`（或通过 MCP `listFolder` + `deleteItem`）。
2. **Step 2 — 备料 + 生成 `TASK.md` + 校验 + 上传**
   - 按第四节准备 `workspace/01_inbox/` 材料；
   - 按第二节对应契约与第五节模板生成 `workspace/00_control/TASK.md`；
   - **必须先运行 `PYTHONPATH=src python3 -m bridge check`**（校验 `TASK.md` 格式 + 全量敏感正则扫描）；
   - 上传 `TASK.md` 至云端 `00_control/`，上传材料至云端 `01_inbox/`。
   - CLI：`gemini-bridge submit --clean-first`（已合并 Step 1 + Step 2）。
3. **Step 3 — 拉取交付物 + 清空云端三区（支持本地 0 Token 后台轮询）**
   - 自动轮询模式：提交后可在本地拉起 `gemini-bridge watch --task-id <id> --interval 60`（0 Token 每分钟轮询 `02_outbox/` 的 `LOCK_` 与 `DONE_` 标记，检测到 `DONE_{task_id}` 或 `OUT_` 稳定后自动拉回并清场）；
   - 手动回收模式：从云端 `02_outbox/` 拉取全部产物至本地 `workspace/02_outbox/`（Google Docs 自动导出 `.md`，Google Sheets 自动导出 `.csv`，原始 `.html`/`.svg` 等原样流式下载，**自动跳过 `LOCK_*` 与 `DONE_*` 标记文件**）；
   - 下载全部无异常后，将云端三区所有文件（含 `LOCK_*`、`DONE_*`、`TASK.md`、`01_inbox/*`、`02_outbox/*`）移入回收站，恢复空闲态；
   - 向用户汇报本地产物的**绝对路径**与关键校验信息（行数/字节数/完整性）。
   - CLI：`gemini-bridge collect [--include-local-inbox]` 或 `gemini-bridge watch --task-id <id>`。

---

## 四、`01_inbox/` 备料规范与正文编写 5 条铁律

### 4.1 备料规则
| 任务类型 | `01_inbox/` 准备动作 | 正文必须写明的输入指令 |
| --- | --- | --- |
| **评审指定 Git Commit 方案/代码修改** | 1. 生成 `00_COMMIT_<shortsha>_DIFF.md`（仅含元信息 + 修改文件的完整 diff，**不要把新增全新大文件重复塞进 diff**）；<br>2. 拷贝本次提交涉及的所有文件完整全文进入 `01_inbox/` | 逐一列出 `01_inbox/` 全部文件名及角色，要求结合 Diff 与全文交叉核对 |
| **代码模块 Review / 架构设计** | 运行 `gemini-bridge prep git-diff` + `gemini-bridge prep bundle --source <dir> --name <mod>` | 写明需读取 `RECENT_CHANGES.md` 与 `src_bundles/*.md` |
| **多份文档交叉深审** | 拷贝全部待审文档至 `01_inbox/`（单文件 `< 15MB`，剔除归档/备份旧版） | 写明需全量读取 `01_inbox/` 文档并列出清单 |
| **纯创作 / 生成（SVG、HTML、脚本）** | 保持 `01_inbox/` 为空 | 正文首段明确写：**「本次为纯创作任务，无需读取 `01_inbox/` 中的任何文件。」** |

### 4.2 正文编写 5 条铁律
1. **先读真实材料再写任务卡**：审查 Git Commit / 目录前，必须先读取真实提交清单与核心改动，把真实模块名、关键修改点写进审查维度，禁止写空泛套话。
2. **禁止与引擎红线冲突**：正文绝不出现“修改/删除 `00_control` 或 `01_inbox`”“发邮件/提 PR”等越权指令。
3. **显式防脑补与未上传边界**：若材料引用了未放入 `01_inbox/` 的外部文件，正文必须声明**严禁脑补外部内容**，将未闭环依赖单独列入《外部引用与待核对边界清单》。
4. **强制溯源与冲突裁决**：评审类任务要求逐条标注「来源文件名 + 章节/原文摘录」，双边口径冲突标记「待人工裁决」。
5. **命名与格式完全对齐引擎第 5 步**：正文显式写出每个交付物的精确命名 `OUT_{task_id}_YYYY-MM-DD_<后缀>`（Google 文档章节、Google 表格首行表头、原始文件及降级代码块要求）。

---

## 五、与 `gemini_task_engine.md` 严格对齐的 `TASK.md` 模板库

### 模板 1：Git Commit / 跨文档方案深审（完整 YAML + 正文全显式）

```markdown
---
task_id: "T20261208_REVIEW_<SHORTSHA>"
status: "ACTIVE_ONCE"
scan_mode: "full"
outputs:
  google_doc: true
  google_sheet: true
  doc_suffix: "CommitReviewReport"
  sheet_suffix: "ReviewIssues"
---

# 角色设定
你是资深系统架构师与跨服务方案深审专家，负责在编码前对本次提交的方案修订执行严格、可溯源的交叉审查。

# 输入材料范围（请全量读取 `01_inbox/` 以下全部文件）
- 提交：`<repo>` `@ <commit_sha>`（`<commit_subject>`）
- `00_COMMIT_<shortsha>_DIFF.md`：本次提交元信息、文件清单与修改文档完整 Diff
- （逐一列出本次放入 `01_inbox/` 的全部完整文档/代码文件名及用途）

# 核心审查维度（结合本次实际改动定制）
1. **跨文档口径一致性**：核对总纲与各子方案之间协议字段、路径、错误码、门禁规则是否完全对齐，捉虫旧表述残留。
2. **并发、锁序与状态机严密性**：核查核心状态转换、锁层级、异常回滚与资源释放是否存在死锁或竞态漏洞。
3. **方案与代码/原型/门禁一致性**：核查文档自称约束与实际原型、构建脚本、测试矩阵是否自洽。
4. **外部未上传引用边界（严禁脑补）**：涉及未放入 `01_inbox/` 的外部文件时禁止猜测，统一列出《外部引用与待核对边界清单》；双边冲突标记「待人工裁决」。

# 交付物与格式要求（统一写入 `02_outbox/`）
1. **Google 文档**：命名为 `OUT_T20261208_REVIEW_<SHORTSHA>_YYYY-MM-DD_CommitReviewReport`，必须包含：
   - 总体结论（`PASS` / `CONDITIONAL PASS` / `BLOCKED`）与核心风险摘要
   - P0 / P1 / P2 分级问题详述（每条标注来源文件名、精确章节/原文摘录与最小改动修复建议）
   - 跨文档口径冲突与「待人工裁决」清单
   - 异常、缺失数据与外部未上传引用边界清单
   - 本次审查覆盖文件核查确认表
2. **Google 表格**：命名为 `OUT_T20261208_REVIEW_<SHORTSHA>_YYYY-MM-DD_ReviewIssues`，首行固定表头：
   `问题编号 | 严重级别(P0/P1/P2) | 所属审查维度 | 涉及文件 | 章节/定位摘录 | 问题描述 | 是否冲突/待人工裁决 | 最小改动修复建议 | 状态`
```

### 模板 2：代码评审（Code Review）

```markdown
---
task_id: "T20261208_CODEREVIEW_01"
status: "ACTIVE_ONCE"
scan_mode: "full"
outputs:
  google_doc: true
  google_sheet: true
  doc_suffix: "CodeReview"
  sheet_suffix: "ReviewIssues"
---

# 角色设定
你是资深主程与 Code Review 专家，聚焦正确性、架构边界、并发/资源安全与可维护性。

# 输入材料范围（请读取 `01_inbox/` 以下文件，跳过 vendor/mock/archive 类文件）
- `RECENT_CHANGES.md`：本次 Git 变更摘要与 Diff
- `src_bundles/*.md`：相关模块聚合源码上下文

# 审查重点
1. 逻辑正确性、边界条件与向后兼容性；
2. 模块分层与职责边界；
3. 并发竞态、连接/文件句柄泄漏、异常吞没与超时背压；
4. 安全红线（注入、路径穿越、凭据硬编码）与单测覆盖缺口。

# 交付物与格式要求（统一写入 `02_outbox/`）
1. **Google 文档**：命名为 `OUT_T20261208_CODEREVIEW_01_YYYY-MM-DD_CodeReview`，给出合并结论（`APPROVE` / `REQUEST_CHANGES` / `COMMENT`），按 `Blocker / Major / Minor / Nit` 分级列明 `文件路径 + 函数/类名` 与最小改动修复建议。
2. **Google 表格**：命名为 `OUT_T20261208_CODEREVIEW_01_YYYY-MM-DD_ReviewIssues`，首行固定表头：
   `编号 | 严重级别(Blocker/Major/Minor/Nit) | 文件与函数位置 | 问题类别 | 问题描述 | 修改建议 | 状态`
```

### 模板 3：纯创作 / 单文件产物（极简 2 行头，与引擎最轻对接）

```markdown
task_id: T20261208_CREATE_01
status: ACTIVE_ONCE

# 输入材料范围
本次为纯创作任务，**无需读取 `01_inbox/` 中的任何文件**。

# 任务目标
请生成一个单文件、零外部依赖、完整无省略的 `output_artifact.html`，实现：<具体功能与视觉/交互要求>。

# 质量与工程要求
1. 全部 HTML / CSS / SVG / JS 内联在单文件中，禁止引用外部 CDN 或外链资源；
2. 严禁出现 `...` 或 `// 其余代码略` 等省略写法。

# 交付要求（写入 `02_outbox/`）
- 优先直接在 `My Drive/Gemini_Bridge/02_outbox/` 创建 `OUT_T20261208_CREATE_01_YYYY-MM-DD_output_artifact.html`；
- 若当前环境无法直接创建该后缀文件，则将完整无省略源码放入 `OUT_T20261208_CREATE_01_YYYY-MM-DD_Artifact`（Google 文档）的独立代码块中交付。
```

---

## 六、提交前自检清单（AI 必查 6 项）

在执行 Step 2 上传前，AI 必须逐项确认：
- [ ] `task_id` 全新唯一，与正文中的 `OUT_{task_id}_YYYY-MM-DD_*` 命名完全一致；
- [ ] `status` 明确设置（单次专项任务为 `ACTIVE_ONCE`）；
- [ ] 正文已显式写明「是否读取 `01_inbox/` 及具体文件清单」（不依赖隐式 YAML 字段）；
- [ ] 正文已显式写明全部交付物类型、精确 `OUT_{task_id}_YYYY-MM-DD_*` 文件名与表格首行表头；
- [ ] 已执行 `PYTHONPATH=src python3 -m bridge check` 且输出 `[OK]`（0 敏感凭据）；
- [ ] 云端三区已完成清场（移入回收站），无旧 `TASK.md` / 旧 `01_inbox` / 旧 `LOCK_*` 残留。
