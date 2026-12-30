/**
 * 旧 Chromium 内核 polyfill 单测（node 环境）。
 *
 * 模拟「旧内核没有这些 API」的做法：先用 Reflect.deleteProperty 删掉 Node 22 自带的
 * 实现（`Promise.withResolvers` / `Promise.try` / `AbortSignal.any` /
 * `Uint8Array.fromBase64` / 全局 `Iterator`），再调 `installLegacyPolyfills()` 断言
 * 补齐且行为符合规范；每例结束按快照还原，避免污染同进程其他用例。
 */
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { installLegacyPolyfills } from './polyfills'

type Resolvers<T> = {
  promise: Promise<T>
  resolve: (value: T | PromiseLike<T>) => void
  reject: (reason?: unknown) => void
}

type PromiseExtras = {
  withResolvers?: <T>() => Resolvers<T>
  try?: <T>(fn: (...args: unknown[]) => T | PromiseLike<T>, ...args: unknown[]) => Promise<T>
}

type AbortSignalExtras = {
  any?: (signals: AbortSignal[]) => AbortSignal
}

type Uint8ArrayExtras = {
  fromBase64?: (base64: string) => Uint8Array
}

type IteratorPrototypeLike = {
  join?: (this: Iterable<unknown>, separator?: string) => string
  [Symbol.iterator]?: () => unknown
}

type IteratorExtras = {
  Iterator?: { prototype: IteratorPrototypeLike }
}

const promiseExtras = Promise as unknown as PromiseExtras
const abortSignalExtras = AbortSignal as unknown as AbortSignalExtras
const uint8ArrayExtras = Uint8Array as unknown as Uint8ArrayExtras
const iteratorExtras = globalThis as unknown as IteratorExtras

const saved: Array<{ target: object; key: PropertyKey; descriptor: PropertyDescriptor | undefined }> = []

/** 删除属性并记下原始描述符，afterEach 逆序还原 */
function removeProperty(target: object, key: PropertyKey): void {
  saved.push({ target, key, descriptor: Object.getOwnPropertyDescriptor(target, key) })
  Reflect.deleteProperty(target, key)
}

/** 模拟旧内核：这些 API 全部不存在 */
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

describe('installLegacyPolyfills（模拟旧内核）', () => {
  it('删掉全部新 API 后调用一次，五个缺口全部补齐', () => {
    simulateLegacyKernel()
    expect(typeof promiseExtras.withResolvers).toBe('undefined')
    expect(typeof promiseExtras.try).toBe('undefined')
    expect(typeof uint8ArrayExtras.fromBase64).toBe('undefined')
    expect(typeof abortSignalExtras.any).toBe('undefined')
    expect(iteratorExtras.Iterator).toBeUndefined()

    installLegacyPolyfills()

    expect(typeof promiseExtras.withResolvers).toBe('function')
    expect(typeof promiseExtras.try).toBe('function')
    expect(typeof uint8ArrayExtras.fromBase64).toBe('function')
    expect(typeof abortSignalExtras.any).toBe('function')
    expect(typeof iteratorExtras.Iterator).toBe('function')
  })

  it('原生已存在时不覆盖（保留同一个函数引用）', () => {
    installLegacyPolyfills()
    const before = {
      withResolvers: promiseExtras.withResolvers,
      try: promiseExtras.try,
      fromBase64: uint8ArrayExtras.fromBase64,
      any: abortSignalExtras.any,
      Iterator: iteratorExtras.Iterator,
    }
    installLegacyPolyfills()
    expect(promiseExtras.withResolvers).toBe(before.withResolvers)
    expect(promiseExtras.try).toBe(before.try)
    expect(uint8ArrayExtras.fromBase64).toBe(before.fromBase64)
    expect(abortSignalExtras.any).toBe(before.any)
    expect(iteratorExtras.Iterator).toBe(before.Iterator)
  })
})

describe('Promise.withResolvers', () => {
  it('返回 { promise, resolve, reject } 且 resolve / reject 生效', async () => {
    simulateLegacyKernel()
    installLegacyPolyfills()

    const wr = promiseExtras.withResolvers
    expect(typeof wr).toBe('function')
    const first = wr!<number>()
    first.resolve(42)
    await expect(first.promise).resolves.toBe(42)

    const second = wr!<string>()
    second.reject(new Error('boom'))
    await expect(second.promise).rejects.toThrow('boom')
  })
})

describe('Promise.try', () => {
  it('同步返回值 → resolve；同步抛错 → rejected promise（而非同步抛出）', async () => {
    simulateLegacyKernel()
    installLegacyPolyfills()

    const promiseTry = promiseExtras.try
    expect(typeof promiseTry).toBe('function')
    await expect(promiseTry!((a: unknown, b: unknown) => `${String(a)}-${String(b)}`, 'x', 'y')).resolves.toBe('x-y')

    const failing = promiseTry!(() => {
      throw new Error('sync boom')
    })
    await expect(failing).rejects.toThrow('sync boom')
  })
})

describe('Uint8Array.fromBase64', () => {
  it('标准 base64 还原为字节', () => {
    simulateLegacyKernel()
    installLegacyPolyfills()

    const fromBase64 = uint8ArrayExtras.fromBase64
    expect(typeof fromBase64).toBe('function')
    const decoded = fromBase64!('aGVsbG8=')
    expect(Array.from(decoded)).toEqual([104, 101, 108, 108, 111])
  })
})

describe('AbortSignal.any', () => {
  it('任一输入已 aborted → 立刻用其 reason 中止', () => {
    simulateLegacyKernel()
    installLegacyPolyfills()

    const any = abortSignalExtras.any
    expect(typeof any).toBe('function')
    const live = new AbortController()
    const dead = new AbortController()
    dead.abort('already-aborted')

    const combined = any!([live.signal, dead.signal])
    expect(combined.aborted).toBe(true)
    expect(combined.reason).toBe('already-aborted')
  })

  it('输入均未中止 → 不中止；之后任一输入 abort 时同步传播 reason', () => {
    simulateLegacyKernel()
    installLegacyPolyfills()

    const any = abortSignalExtras.any
    const first = new AbortController()
    const second = new AbortController()
    const combined = any!([first.signal, second.signal])

    expect(combined.aborted).toBe(false)
    second.abort('stop-now')
    expect(combined.aborted).toBe(true)
    expect(combined.reason).toBe('stop-now')
    // 已中止后再触发另一个输入不得抛错
    expect(() => first.abort('late')).not.toThrow()
    expect(combined.reason).toBe('stop-now')
  })
})

describe('Iterator 占位与 Iterator.prototype.join', () => {
  it('全局 Iterator 缺失时补占位构造器，prototype.join 按可迭代对象展开', () => {
    simulateLegacyKernel()
    installLegacyPolyfills()

    const IteratorCtor = iteratorExtras.Iterator
    expect(typeof IteratorCtor).toBe('function')
    const join = IteratorCtor!.prototype.join
    expect(typeof join).toBe('function')
    expect(join!.call([1, 2, 3], '-')).toBe('1-2-3')
    expect(join!.call(new Set(['a', 'b']), '+')).toBe('a+b')
    expect(join!.call(['only'], '-')).toBe('only')
    expect(typeof IteratorCtor!.prototype[Symbol.iterator]).toBe('function')
  })

  it('Iterator 已存在但缺 join 时只补 join，不替换构造器', () => {
    const fakePrototype: IteratorPrototypeLike = {}
    const fakeIterator = { prototype: fakePrototype }
    removeProperty(globalThis, 'Iterator')
    Object.defineProperty(globalThis, 'Iterator', { value: fakeIterator, configurable: true, writable: true })

    installLegacyPolyfills()

    expect(iteratorExtras.Iterator).toBe(fakeIterator)
    expect(typeof fakePrototype.join).toBe('function')
    expect(fakePrototype.join!.call(['x', 'y'], '/')).toBe('x/y')
  })
})
