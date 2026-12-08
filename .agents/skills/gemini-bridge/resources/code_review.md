---
task_id: "T20261208_CODEREVIEW_<TAG>"
status: "ACTIVE_ONCE"
scan_mode: "full"
outputs:
  google_doc: true
  google_sheet: true
  doc_suffix: "CodeReviewReport"
  sheet_suffix: "ReviewIssues"
---

# 角色设定
你是资深主程、并发与系统安全审计专家，负责对本次代码提交执行代码级、可溯源的深度 Code Review。

# 输入材料范围（请全量读取 `01_inbox/` 以下全部文件）
- 仓库与提交：`<repo>` 分支 `<branch>`（`<range>`）
- `00_COMMITS_<N>X_DIFF.md`：逐提交完整 Diff
- `01_SRC_*.md` ~ `0N_SRC_*.md`：相关模块完整源码包
- `0X_EXTRA_FILES.md`：对应单元测试源码包

# 核心审查维度（结合真实改动定制）
1. **逻辑正确性与并发安全**：核查锁层级（严查 AB-BA 死锁）、状态机转换、异常回滚与跨线程竞态。
2. **资源生命周期与系统调用**：核查 FD/内存泄漏、短写/`EINTR`/`EAGAIN`、连接异常关闭（如 `recv()==0`）与阻塞超时。
3. **构建与安全边界**：核查交叉编译隔离（无 `mock/*` 混入生产）、路径穿越、缓冲区截断与错误码透传。
4. **单元测试审计**：识别“假绿”与缺失的高危负向/并发用例。
5. **外部未上传代码边界（严禁脑补）**：涉及未上传仓库其他模块时禁止猜测，列入《外部未上传依赖与待核对边界清单》。

# 交付物与格式要求（统一写入 `02_outbox/`）
1. **Google 文档**：命名为 `OUT_T20261208_CODEREVIEW_<TAG>_YYYY-MM-DD_CodeReviewReport`，包含：
   - 总体合并结论（`APPROVE` / `REQUEST_CHANGES` / `BLOCKED`）与分 Commit 评级统计
   - P0 / P1 / P2 分级代码问题详述（含 `文件路径 + 函数名/代码摘录`、触发路径与最小补丁建议）
   - 并发锁序与状态机安全推演表
   - 单元测试审计与必补用例清单
   - 外部未上传依赖边界与覆盖文件确认表
2. **Google 表格**：命名为 `OUT_T20261208_CODEREVIEW_<TAG>_YYYY-MM-DD_ReviewIssues`，**务必向首张工作表写入完整表头与全部问题行（切勿留空表）**，首行固定表头：
   `问题编号 | 严重级别(P0/P1/P2) | 所属Commit | 涉及文件与函数 | 代码定位摘录 | 问题描述 | 风险类别(死锁/泄漏/竞态/逻辑/构建/测试) | 最小改动修复建议 | 状态`
