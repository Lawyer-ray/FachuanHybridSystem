/**
 * 旧 Chromium 内核（80–118）最小 polyfill。
 *
 * 为什么手写而不是上 `@vitejs/plugin-legacy`：
 *   - legacy 插件会把 dist 体积从约 8.9MB 抬到约 16MB，且与现行 CSP 冲突；
 *   - 法穿实际只踩到几个现代 API 的「顶层探测 / 首请求调用」：
 *     · pdfjs-dist 6.x modern build 顶层探测 `Iterator.prototype.join`（Chrome 122+），
 *       在完全没有全局 `Iterator` 的旧内核上，`Iterator.prototype` 会直接抛 ReferenceError；
 *     · pdfjs-dist 还依赖 `Promise.withResolvers`（Chrome 119+）、`Promise.try`（128+）、
 *       `Uint8Array.fromBase64`（131+）；
 *     · ky 2.3 的 `AbortSignal.any`（Chrome 116+）在旧内核上 feature-detect 不通过会降级，
 *       但 pdf.js 同样直接调用 `AbortSignal.any`，必须补齐。
 *
 * 边界：这里只保证不再因上述 API 缺失而**启动即崩 / 主线程消息处理抛错**。pdf.js 的
 * worker 跑在独立上下文，拿不到本文件的补丁；<119 内核上的完整 PDF 功能仍需后续评估
 * legacy build 或给 worker 注入同一份 polyfill；Tailwind v4 CSS（`@container` 等）在
 * <111 内核上也需另评估（本次不处理）。
 */

type PromiseResolversResult<T> = {
  promise: Promise<T>
  resolve: (value: T | PromiseLike<T>) => void
  reject: (reason?: unknown) => void
}

type PromiseConstructorView = {
  withResolvers?: <T>() => PromiseResolversResult<T>
  try?: <T>(
    fn: (...args: unknown[]) => T | PromiseLike<T>,
    ...args: unknown[]
  ) => Promise<T>
}

type AbortSignalConstructorView = {
  any?: (signals: AbortSignal[]) => AbortSignal
}

type IteratorPrototypeLike = {
  join?: (this: Iterable<unknown>, separator?: string) => string
  [Symbol.iterator]?: (this: unknown) => unknown
}

type IteratorConstructorLike = {
  prototype: IteratorPrototypeLike
}

type IteratorGlobalView = {
  Iterator?: IteratorConstructorLike
}

type Uint8ArrayConstructorView = {
  fromBase64?: (base64: string) => Uint8Array
}

/**
 * 最小 `Promise.withResolvers`（Chromium 119 起原生）。返回标准三元组，
 * resolve/reject 与 promise 同源，不依赖 `this`，对普通 Promise 足够。
 */
function installPromiseWithResolvers(): void {
  const promiseCtor = Promise as unknown as PromiseConstructorView
  if (typeof promiseCtor.withResolvers === 'function') return

  promiseCtor.withResolvers = function withResolvers<T>(): PromiseResolversResult<T> {
    let resolve!: (value: T | PromiseLike<T>) => void
    let reject!: (reason?: unknown) => void
    const promise = new Promise<T>((res, rej) => {
      resolve = res
      reject = rej
    })
    return { promise, resolve, reject }
  }
}

/**
 * 最小 `Promise.try`（Chromium 128 起原生）：同步异常也必须转成 rejected promise。
 * pdf.js 主线程消息处理（WorkerTransport）每条回调都调 `Promise.try`。
 */
function installPromiseTry(): void {
  const promiseCtor = Promise as unknown as PromiseConstructorView
  if (typeof promiseCtor.try === 'function') return

  promiseCtor.try = function promiseTry<T>(
    fn: (...args: unknown[]) => T | PromiseLike<T>,
    ...args: unknown[]
  ): Promise<T> {
    return new Promise<T>((resolve) => {
      resolve(fn(...args))
    })
  }
}

/**
 * 最小 `Uint8Array.fromBase64`（Chromium 131 起原生）：pdf.js 的签名解压路径使用。
 * 用 `atob` 逐字节还原，不引入额外依赖；只支持标准 base64 字母表（无 base64url）。
 */
function installUint8ArrayFromBase64(): void {
  const ctor = Uint8Array as unknown as Uint8ArrayConstructorView
  if (typeof ctor.fromBase64 === 'function') return

  ctor.fromBase64 = function fromBase64(base64: string): Uint8Array {
    const binary = atob(base64)
    const bytes = new Uint8Array(binary.length)
    for (let i = 0; i < binary.length; i += 1) {
      bytes[i] = binary.charCodeAt(i)
    }
    return bytes
  }
}

/**
 * 最小 `AbortSignal.any`（Chromium 116 起原生）：任一输入已中止则立刻用其
 * reason 中止；否则监听每个输入的 abort（once），首个触发后同步中止结果信号。
 */
function createAbortSignalAny(signals: AbortSignal[]): AbortSignal {
  const controller = new AbortController()
  const list = Array.from(signals)
  const alreadyAborted = list.find((signal) => signal.aborted)
  if (alreadyAborted) {
    controller.abort(alreadyAborted.reason)
    return controller.signal
  }

  const cleanups: Array<() => void> = []
  const abortFrom = (signal: AbortSignal): void => {
    controller.abort(signal.reason)
    for (const cleanup of cleanups) cleanup()
  }

  for (const signal of list) {
    const listener = (): void => abortFrom(signal)
    signal.addEventListener('abort', listener, { once: true })
    cleanups.push(() => signal.removeEventListener('abort', listener))
  }
  return controller.signal
}

function installAbortSignalAny(): void {
  const abortSignalCtor = AbortSignal as unknown as AbortSignalConstructorView
  if (typeof abortSignalCtor.any === 'function') return
  abortSignalCtor.any = createAbortSignalAny
}

/**
 * `Iterator` 最小占位（Chrome 122+ 才有 Iterator helpers）。
 *
 * 为什么必须补：pdf.js 顶层写的是 `typeof Iterator.prototype.join`——即便
 * `typeof Iterator` 为 `'undefined'`，成员访问 `.prototype` 仍会抛 ReferenceError。
 * 有了占位后 pdf.js 的探测能平安走完；若它直接调 `Iterator.prototype.join.call(x, sep)`，
 * 下面的实现按可迭代对象展开，语义正确。但这只是「不崩」的兜底，不代表 pdf.js
 * 全部功能在旧内核可用。
 */
function installIteratorJoin(): void {
  const iteratorGlobal = globalThis as unknown as IteratorGlobalView
  const join = function join(this: Iterable<unknown>, separator?: string): string {
    return Array.from(this).join(separator)
  }

  const existing = iteratorGlobal.Iterator
  if (!existing) {
    const prototype: IteratorPrototypeLike = {
      join,
      [Symbol.iterator](this: unknown) {
        return this
      },
    }
    const IteratorStub = function IteratorStub(): void {
      // 仅作为全局构造器占位，pdf.js 不会实例化它。
    }
    ;(IteratorStub as unknown as IteratorConstructorLike).prototype = prototype
    iteratorGlobal.Iterator = IteratorStub
    return
  }

  if (typeof existing.prototype.join !== 'function') {
    existing.prototype.join = join
  }
  if (typeof existing.prototype[Symbol.iterator] !== 'function') {
    existing.prototype[Symbol.iterator] = function iterator(this: unknown) {
      return this
    }
  }
}

/**
 * 安装全部旧内核 polyfill；幂等，可重复调用。
 * 入口 `main.tsx` 第一行 import 本模块，模块加载时自动执行一次。
 */
export function installLegacyPolyfills(): void {
  installPromiseWithResolvers()
  installPromiseTry()
  installUint8ArrayFromBase64()
  installAbortSignalAny()
  installIteratorJoin()
}

installLegacyPolyfills()
