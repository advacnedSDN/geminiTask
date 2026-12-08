task_id: T20261208_CREATE_<TAG>
status: ACTIVE_ONCE

# 输入材料范围
本次为纯创作任务，**无需读取 `01_inbox/` 中的任何文件**。

# 任务目标
请生成一个单文件、零外部依赖、完整无省略的 `<artifact_name>.html`，实现：<具体功能、视觉风格、交互与动效要求>。

# 工程质量要求
1. 全部 HTML / CSS / SVG / JS 内联在单个文件中，严禁引用任何外部 CDN、字体或外链资源；
2. 代码完整无省略（严禁出现 `...` 或 `// 其余代码略`）。

# 交付要求（统一写入 `02_outbox/`）
- 优先直接在 `My Drive/Gemini_Bridge/02_outbox/` 创建 `OUT_T20261208_CREATE_<TAG>_YYYY-MM-DD_<artifact_name>.html`；
- 若当前环境无法直接创建该后缀文件，则将完整无省略源码放入 `OUT_T20261208_CREATE_<TAG>_YYYY-MM-DD_Artifact`（Google 文档）的独立代码块中交付。
