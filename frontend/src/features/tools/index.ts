/**
 * 小工具域（features/tools）对外出口。
 *
 * 页面走 lazy 出口（同 workbench）：`ToolsPageLazy` / `preloadToolsPage` 从
 * `./lazy` 再导出，入口只取 lazy 出口，不会把本域钉进首屏 chunk。
 * 工具卡（ToolDock / 四张卡）已归本域独占，首页不再渲染。
 */

export { preloadToolsPage, ToolsPageLazy } from './lazy'
export { ToolsPage } from './components/ToolsPage'
export { CourtSmsCard } from './components/tools/CourtSmsCard'
export { DocToolCard } from './components/tools/DocToolCard'
export { DocParseCard } from './components/tools/DocParseCard'
export { RenewalCard } from './components/tools/RenewalCard'
