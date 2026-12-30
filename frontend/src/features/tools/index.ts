/**
 * 小工具域（features/tools）对外出口。
 *
 * 页面走 lazy 出口（同 workbench）：`ToolsPageLazy` / `preloadToolsPage` 从
 * `./lazy` 再导出，入口只取 lazy 出口，不会把本域钉进首屏 chunk。
 * 首页快捷工具坞的轻出口见 `./tool-dock`（不走本桶，避免拖入 ToolsPage）。
 */

export { preloadToolsPage, ToolsPageLazy } from './lazy'
export { ToolsPage } from './components/ToolsPage'
export { ToolDock } from './components/ToolDock'
