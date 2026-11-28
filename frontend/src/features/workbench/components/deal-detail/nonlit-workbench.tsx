/**
 * 非诉线 · 工作台出口。
 *
 * 两条非诉脊椎各配一个工作台，**数据全部来自真实来源**（2026-11 收口：原先三个
 * 演示工作台及其 `demo-nonlit/` 数据桶已整体下线）：
 *
 *   · 常年顾问  → `./AdvisorWorkbench`（合同期限 + 合同文件夹事项 + 续签建议）
 *   · 跨境审查  → `./CrossBorderWorkbench`（合同事实 + BARLC 外国法条核验）
 *   · 专项服务  → **没有工作台**：那一屏的主交互是「阶段与交付物」表本身
 *                 （`PhaseListCard`，读写 `Contract.stages`），外加只读的
 *                 `SpecialProgressCard` 汇总，不需要再套一层演示版面。
 *
 * 本文件保留为一个**出口而不是分流器**：`NonLitDetailPage` 与各 dom 测试 mock 的
 * 都是 `./nonlit-workbench`，换成别的模块路径会让 mock 边界静默失效。
 */

export { AdvisorWorkbench } from './AdvisorWorkbench'
export { CrossBorderWorkbench } from './CrossBorderWorkbench'
