// @vitest-environment jsdom
/**
 * FachuanBridge v2（MAC-06）单测：路由 → 业务归属解析、contextSync / onlyOfficeDirty
 * 上报与下行回执、并排态可见性注入、未安装原生壳时的 no-op 清理。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  NATIVE_BRIDGE_VERSION,
  installNativeBridge,
  isNativeBridgeAvailable,
  isWebOnlyOfficeDirty,
  parseScopeFromRoute,
  reportContextSync,
  reportOnlyOfficeDirty,
} from './nativeBridge'

interface PostedMessage {
  v?: number
  type?: string
  payload?: Record<string, unknown>
}

function installFakeNativeHandler(): { posted: PostedMessage[]; restore: () => void } {
  const posted: PostedMessage[] = []
  const w = window as unknown as {
    webkit?: { messageHandlers?: Record<string, { postMessage?: (m: unknown) => void }> }
  }
  const previous = w.webkit
  w.webkit = {
    messageHandlers: {
      nativeAuth: { postMessage: (m: unknown) => { posted.push(m as PostedMessage) } },
    },
  }
  return {
    posted,
    restore: () => {
      if (previous === undefined) delete w.webkit
      else w.webkit = previous
    },
  }
}

describe('parseScopeFromRoute', () => {
  it('parses nested case route under project first', () => {
    expect(parseScopeFromRoute('/projects/12/cases/34/files')).toEqual({ scopeKind: 'case', refId: 34 })
  })

  it('parses top-level case, project, and global fallbacks', () => {
    expect(parseScopeFromRoute('/cases/7')).toEqual({ scopeKind: 'case', refId: 7 })
    expect(parseScopeFromRoute('/projects/5/contracts')).toEqual({ scopeKind: 'contract', refId: 5 })
    expect(parseScopeFromRoute('/dashboard')).toEqual({ scopeKind: 'global', refId: null })
    expect(parseScopeFromRoute('/cases/0')).toEqual({ scopeKind: 'global', refId: null })
  })
})

describe('native bridge reporting', () => {
  let fake: ReturnType<typeof installFakeNativeHandler> | null = null
  let activeCleanup: (() => void) | null = null

  beforeEach(() => {
    document.head.innerHTML = ''
    delete (window as unknown as { __FACHUAN_NATIVE_SPLIT__?: boolean }).__FACHUAN_NATIVE_SPLIT__
    delete (window as unknown as { __fachuanNativeBridge?: unknown }).__fachuanNativeBridge
  })

  afterEach(() => {
    activeCleanup?.()
    activeCleanup = null
    fake?.restore()
    fake = null
    vi.restoreAllMocks()
  })

  function install(): () => void {
    activeCleanup = installNativeBridge()
    return activeCleanup
  }

  it('is unavailable without a native message handler', () => {
    expect(isNativeBridgeAvailable()).toBe(false)
    expect(reportContextSync()).toBe(false)
  })

  it('reports contextSync with v2 envelope and scope detected from location', () => {
    fake = installFakeNativeHandler()
    window.history.replaceState({}, '', '/cases/9?subpath=1-%E5%90%88%E5%90%8C')
    document.title = '示例案件'
    expect(isNativeBridgeAvailable()).toBe(true)
    expect(reportContextSync()).toBe(true)
    expect(fake.posted).toHaveLength(1)
    const message = fake.posted[0]!
    expect(message.v).toBe(NATIVE_BRIDGE_VERSION)
    expect(message.type).toBe('contextSync')
    expect(message.payload?.route).toBe('/cases/9?subpath=1-%E5%90%88%E5%90%8C')
    expect(message.payload?.scopeKind).toBe('case')
    expect(message.payload?.refId).toBe(9)
    expect(message.payload?.title).toBe('示例案件')
  })

  it('rejects unsafe contextSync override routes and sets global ref to null', () => {
    fake = installFakeNativeHandler()
    window.history.replaceState({}, '', '/dashboard')
    expect(reportContextSync({ route: '//evil.test/x' })).toBe(true)
    expect(fake.posted[0]?.payload?.route).toBe('/')
    expect(fake.posted[0]?.payload?.scopeKind).toBe('global')
    expect(fake.posted[0]?.payload?.refId).toBeNull()
  })

  it('reports onlyOfficeDirty only for valid payloads', () => {
    fake = installFakeNativeHandler()
    expect(reportOnlyOfficeDirty({ ownerKind: 'case', ownerId: 3, subpath: 'a.docx', dirty: true })).toBe(true)
    expect(fake.posted[0]?.type).toBe('onlyOfficeDirty')
    expect(fake.posted[0]?.payload).toEqual({ ownerKind: 'case', ownerId: 3, subpath: 'a.docx', dirty: true })
    expect(reportOnlyOfficeDirty({ ownerKind: 'case', ownerId: 0, subpath: 'a.docx', dirty: true })).toBe(false)
    expect(reportOnlyOfficeDirty({ ownerKind: 'case', ownerId: 3, subpath: '../escape.docx', dirty: true })).toBe(false)
  })

  it('installs the v2 receive api, reports route changes, and cleans up', async () => {
    fake = installFakeNativeHandler()
    window.history.replaceState({}, '', '/cases/1')
    install()
    await vi.waitFor(() => {
      expect(fake!.posted.some((m) => m.type === 'contextSync')).toBe(true)
    })
    const reported = fake.posted.filter((m) => m.type === 'contextSync')
    expect(reported.length).toBeGreaterThanOrEqual(1)
    expect(reported[reported.length - 1]?.payload?.route).toBe('/cases/1')

    const api = (window as unknown as {
      __fachuanNativeBridge?: { receive: (envelope: unknown) => void; reportContextSync: () => boolean }
    }).__fachuanNativeBridge
    expect(api).toBeDefined()
    expect(api?.reportContextSync()).toBe(true)

    const before = fake.posted.length
    window.history.pushState({}, '', '/projects/2')
    await vi.waitFor(() => {
      expect(fake!.posted.length).toBeGreaterThan(before)
    })
    expect(fake.posted[fake.posted.length - 1]?.payload?.scopeKind).toBe('contract')
    activeCleanup?.()
    activeCleanup = null
    expect((window as unknown as { __fachuanNativeBridge?: unknown }).__fachuanNativeBridge).toBeUndefined()
  })

  it('applies onlyOfficeDirty from native envelope and notifies canvas hook and CustomEvent', async () => {
    fake = installFakeNativeHandler()
    install()
    const refreshed: unknown[] = []
    const events: unknown[] = []
    const hook = (window as unknown as { __fachuanOnlyOfficeCanvas?: { refreshFromDisk?: (e: unknown) => void } })
    hook.__fachuanOnlyOfficeCanvas = { refreshFromDisk: (e) => refreshed.push(e) }
    window.addEventListener('fachuan:onlyoffice-dirty', (e) => events.push((e as CustomEvent).detail))

    ;(window as unknown as { __fachuanNativeBridge?: { receive: (e: unknown) => void } }).__fachuanNativeBridge?.receive({
      v: 2,
      type: 'onlyOfficeDirty',
      payload: { ownerKind: 'contract', ownerId: 4, subpath: '1-合同/主合同.docx', dirty: true },
    })
    await Promise.resolve()
    await Promise.resolve()

    expect(isWebOnlyOfficeDirty('contract', 4, '1-合同/主合同.docx')).toBe(true)
    expect(refreshed).toHaveLength(1)
    expect(events).toHaveLength(1)

    // 非 v2 / 未知 type / 非法载荷一律忽略
    ;(window as unknown as { __fachuanNativeBridge?: { receive: (e: unknown) => void } }).__fachuanNativeBridge?.receive({
      v: 1,
      type: 'onlyOfficeDirty',
      payload: { ownerKind: 'contract', ownerId: 4, subpath: 'x', dirty: false },
    })
    ;(window as unknown as { __fachuanNativeBridge?: { receive: (e: unknown) => void } }).__fachuanNativeBridge?.receive({
      v: 2,
      type: 'unknownType',
      payload: {},
    })
    ;(window as unknown as { __fachuanNativeBridge?: { receive: (e: unknown) => void } }).__fachuanNativeBridge?.receive({
      v: 2,
      type: 'onlyOfficeDirty',
      payload: { ownerKind: 'case', ownerId: -1, subpath: 'x', dirty: true },
    })
    await Promise.resolve()
    expect(refreshed).toHaveLength(1)
    expect(isWebOnlyOfficeDirty('contract', 4, '1-合同/主合同.docx')).toBe(true)

  })

  it('answers requestUiSnapshot with empty state when the page declares none', async () => {
    fake = installFakeNativeHandler()
    install()
    ;(window as unknown as { __fachuanNativeBridge?: { receive: (e: unknown) => void } }).__fachuanNativeBridge?.receive({
      v: 2,
      type: 'requestUiSnapshot',
      payload: { requestId: 'req-1' },
    })
    await vi.waitFor(() => {
      expect(fake!.posted.some((m) => m.type === 'uiSnapshotReply')).toBe(true)
    })
    const reply = fake.posted.find((m) => m.type === 'uiSnapshotReply')
    expect(reply).toBeDefined()
    expect(reply?.payload?.requestId).toBe('req-1')
    expect(reply?.payload?.note).toBe('页面没有声明状态')
  })

  it('reports dispatchUiAction error ack when action is missing', async () => {
    fake = installFakeNativeHandler()
    install()
    ;(window as unknown as { __fachuanNativeBridge?: { receive: (e: unknown) => void } }).__fachuanNativeBridge?.receive({
      v: 2,
      type: 'dispatchUiAction',
      payload: { callId: 'call-1' },
    })
    await vi.waitFor(() => {
      expect(fake!.posted.some((m) => m.type === 'uiActionAck')).toBe(true)
    })
    const ack = fake.posted.find((m) => m.type === 'uiActionAck')
    expect(ack?.payload?.callId).toBe('call-1')
    expect(ack?.payload?.status).toBe('error')
    expect(ack?.payload?.code).toBe('invalid_args')
  })

  it('injects split layout CSS only while __FACHUAN_NATIVE_SPLIT__ is true', () => {
    fake = installFakeNativeHandler()
    const w = window as unknown as { __FACHUAN_NATIVE_SPLIT__?: boolean }
    w.__FACHUAN_NATIVE_SPLIT__ = true
    install()
    expect(document.getElementById('fachuan-native-split-style')).not.toBeNull()
    window.dispatchEvent(new Event('fachuan:native-split'))
    expect(document.getElementById('fachuan-native-split-style')).not.toBeNull()
    w.__FACHUAN_NATIVE_SPLIT__ = false
    window.dispatchEvent(new Event('fachuan:native-split'))
    expect(document.getElementById('fachuan-native-split-style')).toBeNull()
    delete w.__FACHUAN_NATIVE_SPLIT__
  })

  it('returns a no-op cleanup when no native handler is present', () => {
    const cleanup = installNativeBridge()
    expect(typeof cleanup).toBe('function')
    expect(isNativeBridgeAvailable()).toBe(false)
    cleanup()
  })
})
