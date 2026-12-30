/**
 * 旧内核 pdf.js legacy build + worker 线程 polyfill 单测（node 环境）。
 *
 * 两条独立断言：
 *   1. `pdfjs-dist/legacy/build/pdf.mjs` 可直接 import，且导出 `getDocument` /
 *      `GlobalWorkerOptions`（`pdfjs.ts` 依赖的形状）；legacy build 自带 core-js
 *      覆盖 `Promise.try` / `Uint8Array.fromBase64` / Iterator helpers。
 *   2. 删掉 Node 自带的现代 API 模拟旧内核后，import `pdf.worker.entry` 能恢复
 *      `Promise.withResolvers` / `Iterator` 等，且 worker bundle 求值不抛错
 *      （`globalThis.pdfjsWorker.WorkerMessageHandler` 就位）——这是 worker 线程
 *      独立上下文能跑起来的前提。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

type PromiseExtras = {
  withResolvers?: <T>() => { promise: Promise<T>; resolve: (v: T) => void; reject: (r?: unknown) => void }
  try?: (...args: unknown[]) => unknown
}
type Uint8ArrayExtras = { fromBase64?: (base64: string) => Uint8Array }
type AbortSignalExtras = { any?: (signals: AbortSignal[]) => AbortSignal }
type IteratorExtras = { Iterator?: { prototype: { join?: (sep?: string) => string } } }

const promiseExtras = Promise as unknown as PromiseExtras
const uint8ArrayExtras = Uint8Array as unknown as Uint8ArrayExtras
const abortSignalExtras = AbortSignal as unknown as AbortSignalExtras
const iteratorExtras = globalThis as unknown as IteratorExtras

const saved: Array<{ target: object; key: PropertyKey; descriptor: PropertyDescriptor | undefined }> = []

function removeProperty(target: object, key: PropertyKey): void {
  saved.push({ target, key, descriptor: Object.getOwnPropertyDescriptor(target, key) })
  Reflect.deleteProperty(target, key)
}

/** 模拟旧内核（Chromium < 119）：pdf.js 依赖的现代 API 全部不存在 */
function simulateLegacyKernel(): void {
  removeProperty(Promise, 'withResolvers')
  removeProperty(Promise, 'try')
  removeProperty(Uint8Array, 'fromBase64')
  removeProperty(AbortSignal, 'any')
  removeProperty(globalThis, 'Iterator')
}

beforeEach(() => {
  saved.length = 0
})

afterEach(() => {
  for (const entry of saved.reverse()) {
    if (entry.descriptor) {
      Object.defineProperty(entry.target, entry.key, entry.descriptor)
    } else {
      Reflect.deleteProperty(entry.target, entry.key)
    }
  }
  saved.length = 0
})

describe('pdfjs-dist legacy build（主线程）', () => {
  it('legacy/build/pdf.mjs 可 import，导出 getDocument 与 GlobalWorkerOptions', async () => {
    const legacy = await import('pdfjs-dist/legacy/build/pdf.mjs')
    expect(typeof legacy.getDocument).toBe('function')
    expect(legacy.GlobalWorkerOptions).toBeTruthy()
    expect(typeof legacy.version).toBe('string')
  })
})

describe('pdf.worker.entry（worker 线程 polyfill 注入）', () => {
  // 入口模块的 polyfill 只在首次求值时执行；每例都要有「刚删完 API」的初始状态，
  // 所以重置模块缓存让 `import('./pdf.worker.entry')` 重新走一遍求值顺序。
  beforeEach(() => {
    vi.resetModules()
  })

  it('删掉现代 API 后 import 入口：补齐 Promise.withResolvers / Iterator，worker handler 就位且不抛错', async () => {
    simulateLegacyKernel()
    expect(typeof promiseExtras.withResolvers).toBe('undefined')
    expect(iteratorExtras.Iterator).toBeUndefined()

    // 入口先求值 ../polyfills（顶层装好全局 API），再求值 legacy worker bundle；
    // 若顺序颠倒，worker bundle 的类字段初始化会在 Promise.withResolvers() 处抛 TypeError。
    await expect(import('./pdf.worker.entry')).resolves.toBeTruthy()

    expect(typeof promiseExtras.withResolvers).toBe('function')
    expect(typeof promiseExtras.try).toBe('function')
    expect(typeof uint8ArrayExtras.fromBase64).toBe('function')
    expect(typeof abortSignalExtras.any).toBe('function')
    expect(typeof iteratorExtras.Iterator).toBe('function')
    expect(typeof iteratorExtras.Iterator?.prototype.join).toBe('function')

    const pdfjsWorker = (globalThis as { pdfjsWorker?: { WorkerMessageHandler?: unknown } }).pdfjsWorker
    expect(pdfjsWorker?.WorkerMessageHandler).toBeTruthy()
  })

  it('补齐的 Promise.withResolvers 行为可用（resolve/reject 生效）', async () => {
    simulateLegacyKernel()
    await import('./pdf.worker.entry')

    const wr = promiseExtras.withResolvers
    expect(typeof wr).toBe('function')
    const { promise, resolve } = wr!<number>()
    resolve(7)
    await expect(promise).resolves.toBe(7)
  })
})
