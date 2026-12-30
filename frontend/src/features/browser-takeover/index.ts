/**
 * 远程浏览器接管域对外出口。
 *
 * 跨 feature 只能从 `@/features/browser-takeover` 引（frontend/CLAUDE.md 红线 2）：
 * - 组件：`BrowserTakeoverDialog`（挂到开票 / 归档 / GSXT / 快递等业务按钮的弹窗）
 * - hook：`useTakeoverSession`（需要自建外壳时复用会话状态机）
 * - API：能力探测 / 会话生命周期 / 帧轮询 / 输入注入 / 关闭
 */

export { BrowserTakeoverDialog } from './components/BrowserTakeoverDialog'

export {
  useTakeoverSession,
  type TakeoverState,
  type UseTakeoverSessionOptions,
  type UseTakeoverSessionResult,
} from './hooks/use-takeover-session'

export {
  browserCapabilitiesApi,
  browserTakeoverApi,
  closeTakeoverSession,
  getBrowserCapabilities,
  getTakeoverSession,
  listTakeoverSessions,
  pollTakeoverFrame,
  sendTakeoverInput,
  startTakeoverSession,
  type BrowserCapabilities,
  type TakeoverInput,
  type TakeoverInputAction,
  type TakeoverInputResult,
  type TakeoverSession,
  type TakeoverStartResult,
} from './api'
