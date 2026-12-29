/**
 * FachuanBridge v2：原生 macOS 壳 ↔ Web 的双向业务语义桥（MAC-06）。
 *
 * - 复用 `window.webkit.messageHandlers.nativeAuth`（原生侧 `WebBridgeMessageRouter`
 *   分流 v1 token 消息与 v2 业务信封）；
 * - 上行：路由变化上报 `contextSync`、画布脏态上报 `onlyOfficeDirty`，收到原生命令回
 *   `uiActionAck` / `uiSnapshotReply`；
 * - 下行：`dispatchUiAction`（交既有 `runUiAction` 执行器）、`requestUiSnapshot`
 *   （读页面状态注册表）、`onlyOfficeDirty`（通知画布刷新）；
 * - 仅在 `window.__FACHUAN_NATIVE_SPLIT__ === true`（原生「并排」态）时隐藏 Web 端
 *   重复 AI 入口，普通浏览器环境零副作用；重模块一律动态 import。
 */

import type { UiToolPorts } from './ui-tools'

export const NATIVE_BRIDGE_VERSION = 2
const NATIVE_HANDLER_NAMES = ['nativeAuth', 'fachuanBridge', 'nativeBridge'] as const
const SPLIT_STYLE_ID = 'fachuan-native-split-style'

export type NativeScopeKind = 'case' | 'contract' | 'global'

export interface NativeBridgeContext {
  route: string
  scopeKind: NativeScopeKind
  refId: number | null
  title: string
  subpath?: string
  selectionQuote?: string
}

export interface OnlyOfficeDirtyEvent {
  ownerKind: 'case' | 'contract'
  ownerId: number
  subpath: string
  dirty: boolean
}

export interface NativeRouteScope {
  scopeKind: NativeScopeKind
  refId: number | null
}

export interface OnlyOfficeCanvasHook {
  /** 原生写回磁盘后，画布侧可注册此回调刷新或提示合并。 */
  refreshFromDisk?: (event: OnlyOfficeDirtyEvent) => void
}

export interface NativeBridgeReceiveApi {
  receive(envelope: unknown): void
  reportContextSync(override?: Partial<NativeBridgeContext>): boolean; reportOnlyOfficeDirty(event: OnlyOfficeDirtyEvent): boolean
}

interface NativeMessageHandler {
  postMessage?: (message: unknown) => void
}

interface NativeBridgeWindow extends Window {
  webkit?: { messageHandlers?: Record<string, NativeMessageHandler | undefined> }
  __FACHUAN_NATIVE_SPLIT__?: boolean
  __fachuanNativeBridge?: NativeBridgeReceiveApi
  __fachuanOnlyOfficeCanvas?: OnlyOfficeCanvasHook
  __fachuanCanHibernate?: () => boolean
}

function nativeWindow(): NativeBridgeWindow { return window }
function isRecord(value: unknown): value is Record<string, unknown> { return typeof value === 'object' && value !== null && !Array.isArray(value) }
function clip(value: string, limit: number): string { const chars = Array.from(value); return chars.length <= limit ? value : chars.slice(0, limit).join('') }
function readTrimmedString(value: unknown): string | null { if (typeof value !== 'string') return null; const trimmed = value.trim(); return trimmed.length > 0 ? trimmed : null }
function hasControlChars(value: string): boolean {
  for (const char of value) { const code = char.charCodeAt(0); if (code < 0x20 || code === 0x7f) return true }
  return false
}

function sanitizeRoute(raw: string): string | null {
  const trimmed = raw.trim()
  if (!trimmed || trimmed.length > 512) return null
  if (!trimmed.startsWith('/') || trimmed.startsWith('//') || trimmed.includes('\\') || hasControlChars(trimmed)) return null
  return trimmed
}

function sanitizeSubpath(raw: unknown): string | null {
  if (typeof raw !== 'string') return null
  const trimmed = raw.trim()
  if (!trimmed || trimmed.length > 512 || trimmed.startsWith('/') || trimmed.includes('\\')) return null
  if (hasControlChars(trimmed)) return null
  if (trimmed.split('/').some((segment) => segment === '' || segment === '.' || segment === '..')) return null
  return trimmed
}

function parsePositiveId(raw: string | undefined): number | null {
  const value = raw ? Number(raw) : NaN
  return Number.isSafeInteger(value) && value > 0 ? value : null
}

/** 路由 → 业务归属（与 `frontend/src/app/paths.ts` 的 case / project 路由对应）。 */
export function parseScopeFromRoute(pathname: string): NativeRouteScope {
  const nestedCaseId = parsePositiveId(/^\/projects\/\d+\/cases\/(\d+)(?:\/|$)/.exec(pathname)?.[1])
  if (nestedCaseId !== null) return { scopeKind: 'case', refId: nestedCaseId }
  const caseId = parsePositiveId(/^\/cases\/(\d+)(?:\/|$)/.exec(pathname)?.[1])
  if (caseId !== null) return { scopeKind: 'case', refId: caseId }
  const projectId = parsePositiveId(/^\/projects\/(\d+)(?:\/|$)/.exec(pathname)?.[1])
  if (projectId !== null) return { scopeKind: 'contract', refId: projectId }
  return { scopeKind: 'global', refId: null }
}

function resolveNativePost(): ((message: unknown) => void) | null {
  const handlers = nativeWindow().webkit?.messageHandlers
  if (!handlers) return null
  for (const name of NATIVE_HANDLER_NAMES) {
    const handler = handlers[name]
    const post = handler?.postMessage
    if (handler && typeof post === 'function') return post.bind(handler)
  }
  return null
}

export function isNativeBridgeAvailable(): boolean {
  return typeof window !== 'undefined' && resolveNativePost() !== null
}

function postV2(type: string, payload: unknown): boolean {
  const post = resolveNativePost()
  if (!post) return false
  try {
    post({ v: NATIVE_BRIDGE_VERSION, type, payload })
    return true
  } catch {
    return false
  }
}

function currentSelectionQuote(): string | undefined {
  const raw = window.getSelection?.()?.toString() ?? ''
  const collapsed = raw.replace(/\s+/g, ' ').trim()
  return collapsed ? clip(collapsed, 500) : undefined
}

function readQuerySubpath(): string | undefined {
  const params = new URLSearchParams(window.location.search)
  return sanitizeSubpath(params.get('subpath') ?? params.get('file')) ?? undefined
}

function buildContext(override: Partial<NativeBridgeContext> = {}): NativeBridgeContext {
  const route = sanitizeRoute(override.route ?? (window.location.pathname + window.location.search)) ?? '/'
  const fromRoute = parseScopeFromRoute(route.split('?')[0] ?? route)
  let scopeKind: NativeScopeKind = override.scopeKind ?? fromRoute.scopeKind
  let refId: number | null = override.refId !== undefined ? override.refId : fromRoute.refId
  if (scopeKind === 'global') refId = null
  else if (refId === null || !Number.isSafeInteger(refId) || refId <= 0) { scopeKind = fromRoute.scopeKind; refId = fromRoute.refId }
  const subpath = override.subpath !== undefined ? (sanitizeSubpath(override.subpath) ?? undefined) : readQuerySubpath()
  const quote = override.selectionQuote !== undefined ? override.selectionQuote.trim() : currentSelectionQuote()
  const title = (override.title ?? '').trim() || document.title.trim() || route
  const context: NativeBridgeContext = { route, scopeKind, refId: scopeKind === 'global' ? null : refId, title: clip(title, 120) }
  if (subpath) context.subpath = subpath
  if (quote) context.selectionQuote = clip(quote, 500)
  return context
}

/** 上报当前页面业务上下文（路由变化时自动调用；业务页也可手动补 selectionQuote）。 */
export function reportContextSync(override: Partial<NativeBridgeContext> = {}): boolean {
  if (typeof window === 'undefined') return false
  return postV2('contextSync', buildContext(override))
}

function sanitizeOnlyOfficeDirty(event: OnlyOfficeDirtyEvent): OnlyOfficeDirtyEvent | null {
  if (event.ownerKind !== 'case' && event.ownerKind !== 'contract') return null
  if (!Number.isSafeInteger(event.ownerId) || event.ownerId <= 0) return null
  const subpath = sanitizeSubpath(event.subpath)
  return subpath ? { ownerKind: event.ownerKind, ownerId: event.ownerId, subpath, dirty: event.dirty } : null
}

/** Web → Native：OnlyOffice 画布脏态变化（供原生在写回前判断是否需要合并）。 */
export function reportOnlyOfficeDirty(event: OnlyOfficeDirtyEvent): boolean {
  const sanitized = sanitizeOnlyOfficeDirty(event)
  return sanitized ? postV2('onlyOfficeDirty', sanitized) : false
}

const onlyOfficeDirtyState = new Map<string, boolean>()

function onlyOfficeKey(ownerKind: string, ownerId: number, subpath: string): string {
  return `${ownerKind}:${ownerId}:${subpath}`
}

/** 读取最近一次原生下发的画布脏态；`null` = 未收到过。 */
export function isWebOnlyOfficeDirty(ownerKind: string, ownerId: number, subpath: string): boolean | null {
  const value = onlyOfficeDirtyState.get(onlyOfficeKey(ownerKind, ownerId, subpath))
  return value === undefined ? null : value
}

function readOnlyOfficeDirty(payload: Record<string, unknown>): OnlyOfficeDirtyEvent | null {
  const ownerKind = payload.ownerKind
  if (ownerKind !== 'case' && ownerKind !== 'contract') return null
  const ownerId = payload.ownerId
  if (typeof ownerId !== 'number' || !Number.isSafeInteger(ownerId) || ownerId <= 0) return null
  const subpath = sanitizeSubpath(payload.subpath)
  const dirty = payload.dirty
  if (!subpath || typeof dirty !== 'boolean') return null
  return { ownerKind, ownerId, subpath, dirty }
}

function handleOnlyOfficeDirty(payload: Record<string, unknown>): void {
  const event = readOnlyOfficeDirty(payload)
  if (!event) return
  onlyOfficeDirtyState.set(onlyOfficeKey(event.ownerKind, event.ownerId, event.subpath), event.dirty)
  nativeWindow().__fachuanOnlyOfficeCanvas?.refreshFromDisk?.(event)
  window.dispatchEvent(new CustomEvent<OnlyOfficeDirtyEvent>('fachuan:onlyoffice-dirty', { detail: event }))
}

function isNativeSplitLayout(): boolean {
  return typeof window !== 'undefined' && nativeWindow().__FACHUAN_NATIVE_SPLIT__ === true
}

const SPLIT_HIDE_CSS = [
  'aside[aria-label="Bot"] { display: none !important; }',
  'button[aria-label="Bot"] { display: none !important; }',
  '[data-fachuan-copilot-fab], [data-fachuan-native-hide="copilot"] { display: none !important; }',
].join('\n')

/** 供 macOS WKWebView 休眠探针判断当前页是否处于不可回收的编辑态（OnlyOffice 画布 / 脏表单）。 */
function canHibernateCurrentPage(): boolean {
  if (typeof document === 'undefined') return true
  if (document.querySelector('[data-fachuan-onlyoffice-active="true"], iframe[name="frameEditor"]')) {
    return false
  }
  if (document.querySelector('input:focus, textarea:focus, [data-dirty="true"]')) {
    return false
  }
  return true
}

/** 仅并排态隐藏 Web 端重复的 Copilot 抽屉 / AI 浮球；普通 Web 不加任何样式。 */
function applySplitLayoutVisibility(): void {
  if (typeof document === 'undefined') return
  const existing = document.getElementById(SPLIT_STYLE_ID)
  if (!isNativeSplitLayout()) { existing?.remove(); return }
  if (existing) return
  const style = document.createElement('style')
  style.id = SPLIT_STYLE_ID
  style.textContent = SPLIT_HIDE_CSS
  document.head.appendChild(style)
}

async function ensureUiToolHostPorts(): Promise<void> {
  if (!isNativeSplitLayout()) {
    if (document.querySelector('aside[aria-label="Bot"]') !== null) return
    if (window.location.pathname === '/bot' || window.location.pathname.startsWith('/bot/')) return
  }
  const { setUiToolPorts } = await import('./store/ui-tools')
  setUiToolPorts(createNativeUiToolPorts())
}

function createNativeUiToolPorts(): UiToolPorts {
  return {
    navigate: (to, opts) => {
      if (opts?.replace) window.history.replaceState({}, '', to)
      else window.history.pushState({}, '', to)
      window.dispatchEvent(new PopStateEvent('popstate'))
    },
    currentPath: () => window.location.pathname + window.location.search,
    toast: (message) => {
      void import('sonner').then(({ toast }) => toast(message))
    },
    dispatch: (event, detail) => {
      window.dispatchEvent(new CustomEvent(event, { detail }))
    },
    openCopilot: (ctx) => {
      if (!ctx) return
      const route = ctx.origin === 'case' ? `/cases/${ctx.refId}` : `/projects/${ctx.refId}`
      reportContextSync({ route, scopeKind: ctx.origin, refId: ctx.refId, title: ctx.title })
      if (isNativeSplitLayout()) return
      void import('./launch').then(({ openCopilot }) => openCopilot(ctx))
    },
  }
}

type UiActionAckStatus = 'ok' | 'error' | 'aborted'

interface UiActionAckPayload {
  callId: string
  status: UiActionAckStatus
  detail?: string
  code?: string
  observedLocation?: string
}

function postUiActionAck(ack: UiActionAckPayload): void {
  postV2('uiActionAck', ack)
}

function currentLocation(): string {
  return window.location.pathname + window.location.search
}

async function handleDispatchUiAction(payload: Record<string, unknown>): Promise<void> {
  const callId = readTrimmedString(payload.callId)
  const action = readTrimmedString(payload.action)
  if (!callId) return
  if (!action) {
    postUiActionAck({ callId, status: 'error', code: 'invalid_args', detail: '界面动作指令缺少 action' })
    return
  }
  const args = isRecord(payload.payload) ? payload.payload : isRecord(payload.args) ? payload.args : {}
  await ensureUiToolHostPorts()
  const { useCopilot } = await import('./store')
  await useCopilot.getState().runUiAction({ callId, action, args, route: null, batchId: null, batchIndex: 0 })
  const run = useCopilot.getState().uiToolRuns[callId]
  const observedLocation = currentLocation()
  if (!run) {
    postUiActionAck({ callId, status: 'ok', detail: '动作已在页面执行', observedLocation })
  } else if (run.state === 'ok') {
    postUiActionAck({ callId, status: 'ok', detail: '', observedLocation })
  } else if (run.state === 'aborted') {
    postUiActionAck({ callId, status: 'aborted', detail: run.code ?? '', observedLocation })
  } else {
    postUiActionAck({
      callId,
      status: 'error',
      code: run.code ?? 'executor_error',
      detail: run.code ? `界面动作未完成：${run.code}` : '界面动作未完成',
      observedLocation,
    })
  }
}

async function handleRequestUiSnapshot(payload: Record<string, unknown>): Promise<void> {
  const requestId = readTrimmedString(payload.requestId)
  if (!requestId) return
  const { currentRoute, readPageState } = await import('./ui-tools')
  const read = readPageState()
  if (read) {
    const { state, route, availableActions, blockedActions, privateState } = read
    postV2('uiSnapshotReply', { requestId, state, route, availableActions, blockedActions, privateState })
    return
  }
  postV2('uiSnapshotReply', { requestId, state: {}, route: currentRoute(), note: '页面没有声明状态', availableActions: [], blockedActions: [], privateState: {} })
}

interface NormalizedEnvelope {
  type: string
  payload: Record<string, unknown>
}

function normalizeEnvelope(raw: unknown): NormalizedEnvelope | null {
  if (!isRecord(raw) || raw.v !== NATIVE_BRIDGE_VERSION) return null
  if (typeof raw.type !== 'string' || raw.type.length === 0) return null
  const nested = isRecord(raw.payload) ? raw.payload : null
  return { type: raw.type, payload: nested ? { ...raw, ...nested } : raw }
}

async function handleNativeEnvelope(raw: unknown): Promise<void> {
  const envelope = normalizeEnvelope(raw)
  if (!envelope) return
  if (envelope.type === 'dispatchUiAction') await handleDispatchUiAction(envelope.payload)
  else if (envelope.type === 'requestUiSnapshot') await handleRequestUiSnapshot(envelope.payload)
  else if (envelope.type === 'onlyOfficeDirty') handleOnlyOfficeDirty(envelope.payload)
}

let scheduledReport: number | null = null
let lastReportedKey = ''
let activeCleanup: (() => void) | null = null

function reportKey(): string {
  const title = typeof document === 'undefined' ? '' : document.title
  return `${window.location.pathname}${window.location.search}|${title}`
}

function scheduleRouteReport(delayMs = 120): void {
  if (typeof window === 'undefined') return
  if (scheduledReport !== null) window.clearTimeout(scheduledReport)
  scheduledReport = window.setTimeout(() => {
    scheduledReport = null
    const key = reportKey()
    if (key === lastReportedKey) return
    lastReportedKey = key
    reportContextSync()
  }, delayMs)
}

/**
 * 安装原生桥（幂等；建议在 `frontend/src/main.tsx` 启动时调用，让 contextSync 在任意
 * 页面都能上报，不依赖 Copilot 域 chunk 是否加载）。普通 Web 返回只卸监听的清理函数。
 */
export function installNativeBridge(): () => void {
  if (typeof window === 'undefined') return () => {}
  if (activeCleanup) return activeCleanup
  applySplitLayoutVisibility()
  const onSplit = (): void => { applySplitLayoutVisibility() }
  window.addEventListener('fachuan:native-split', onSplit)
  if (!isNativeBridgeAvailable()) {
    const cleanup = (): void => {
      window.removeEventListener('fachuan:native-split', onSplit)
      activeCleanup = null
    }
    activeCleanup = cleanup
    return cleanup
  }
  const previousApi = nativeWindow().__fachuanNativeBridge
  const previousCanHibernate = nativeWindow().__fachuanCanHibernate
  nativeWindow().__fachuanCanHibernate = canHibernateCurrentPage
  nativeWindow().__fachuanNativeBridge = {
    receive: (envelope) => { void handleNativeEnvelope(envelope) },
    reportContextSync,
    reportOnlyOfficeDirty,
  }
  const onBridgeEvent = (event: Event): void => { void handleNativeEnvelope((event as CustomEvent<unknown>).detail) }
  window.addEventListener('fachuan:native-bridge', onBridgeEvent)
  const onRoute = (): void => { scheduleRouteReport() }
  window.addEventListener('popstate', onRoute)
  window.addEventListener('hashchange', onRoute)
  const originalPush = window.history.pushState.bind(window.history)
  const originalReplace = window.history.replaceState.bind(window.history)
  window.history.pushState = function pushStatePatched(data: unknown, unused: string, url?: string | URL | null): void {
    originalPush(data, unused, url); scheduleRouteReport()
  }
  window.history.replaceState = function replaceStatePatched(data: unknown, unused: string, url?: string | URL | null): void {
    originalReplace(data, unused, url); scheduleRouteReport()
  }
  scheduleRouteReport(0)
  const cleanup = (): void => {
    if (scheduledReport !== null) { window.clearTimeout(scheduledReport); scheduledReport = null }
    window.removeEventListener('fachuan:native-split', onSplit)
    window.removeEventListener('fachuan:native-bridge', onBridgeEvent)
    window.removeEventListener('popstate', onRoute)
    window.removeEventListener('hashchange', onRoute)
    window.history.pushState = originalPush
    window.history.replaceState = originalReplace
    if (previousApi === undefined) delete nativeWindow().__fachuanNativeBridge; else nativeWindow().__fachuanNativeBridge = previousApi
    if (previousCanHibernate === undefined) delete nativeWindow().__fachuanCanHibernate; else nativeWindow().__fachuanCanHibernate = previousCanHibernate
    lastReportedKey = ''
    activeCleanup = null
  }
  activeCleanup = cleanup
  return cleanup
}
