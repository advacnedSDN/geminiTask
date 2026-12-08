---
task_id: "T20261208_EXAMPLE_01"
status: "ACTIVE_ONCE"
scan_mode: "full"
lookback_days: 3
target_files: []
exclude_keywords:
  - "archive"
  - "backup"
outputs:
  google_doc: true
  google_sheet: true
  doc_suffix: "Report"
  sheet_suffix: "Issues"
skill_ref: ""
---

# 示例任务：跨文档技术方案深审

复制本文件为 `workspace/00_control/TASK.md` 后按需修改（`TASK.md` 已在 `.gitignore` 中排除，不会泄露你的私有任务内容）。

## 任务指令
请审阅 `01_inbox/` 中的全部设计文档，按 P0 / P1 / P2 分级列出协议冲突、架构隐患与缺失字段，并在 `02_outbox/` 输出结构化报告与问题追踪表。
