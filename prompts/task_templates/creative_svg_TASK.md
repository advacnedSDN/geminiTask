---
task_id: "T20261208_SVG_ANIM_01"
status: "ACTIVE_ONCE"
scan_mode: "none"
lookback_days: 1
target_files: []
exclude_keywords: []
outputs:
  google_doc: true
  google_sheet: false
  doc_suffix: "SvgSpec"
  raw_files:
    - "bridge_workflow.svg"
skill_ref: ""
---

# 角色设定
你是资深 SVG 动效工程师与可视化设计师，擅长编写纯原生、零外部依赖、可在任意现代浏览器直接打开预览的 SVG + CSS/SMIL 矢量动画。

# 任务目标
为「本地脚本 → Google Drive 三区隔离 → Gemini Web Task → 结果回流本地」的工作流，设计并生成一幅**深色科技风、高可读性的 SVG 循环流程图动画**。

# 视觉与技术要求
1. **画布规格**：`viewBox="0 0 1200 520"`，响应式缩放，深色渐变背景（`#0B1020` → `#121A30`）。
2. **布局元素**：
   - 左侧：本地工程区（CLI 预处理与安全过滤）
   - 中间：Google Drive 三区隔离卡片（`00_control`、`01_inbox`、`02_outbox`）
   - 右侧：Gemini Web Task 云端沙盒引擎
3. **动画细节**：
   - 使用 `<animateMotion>` 或 CSS `@keyframes stroke-dashoffset` 表现数据流脉冲沿连线循环流动（上行蓝色、下行绿色、只读边界虚线锁标微呼吸）。
   - 全部样式与动画内联在单个 `.svg` 文件中，**禁止引用任何外部字体/图片/CDN**，确保离线双击浏览器即可完整播放。
4. **中文可读性**：使用系统无衬线字体栈（`"PingFang SC", "Microsoft YaHei", system-ui, sans-serif`），留足文字边距防止重叠截断。

# 交付要求
- 交付完整、未经省略、可直接保存打开的 `bridge_workflow.svg` 源码（优先直写 `.svg`，若环境受限则完整内嵌于 `SvgSpec` 文档的代码块中）。
- 在 `SvgSpec` 文档中附带简明设计说明（配色表、动效时序参数、可定制修改点）。
