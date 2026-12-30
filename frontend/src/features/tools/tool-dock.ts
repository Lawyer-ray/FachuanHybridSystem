/**
 * 轻出口：只导出首页快捷工具坞 ToolDock。
 *
 * 首页（home 域）要渲染四张快捷工具卡，但不能走 tools 桶出口——桶里静态
 * re-export 了 ToolsPage 及其四个重工具块，会把整个小工具页钉进首屏 chunk。
 * 与 material-prep/message-content 同一先例，仅在 eslint allowlist 放行这一条。
 */
export { ToolDock } from './components/ToolDock'
