// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Metric } from 'web-vitals'

import { setupWebVitals } from './web-vitals'

const key = 'fachuan:web-vitals'

afterEach(() => {
  vi.restoreAllMocks()
  vi.doUnmock('web-vitals')
  sessionStorage.removeItem(key)
  delete window.__fachuanWebVitals
})

describe('setupWebVitals', () => {
  it('默认及非显式启用时不加载动态库，不暴露快照', async () => {
    const load = vi.fn(() => ({}))
    vi.doMock('web-vitals', load)
    await setupWebVitals()
    sessionStorage.setItem(key, '0')
    await setupWebVitals()
    expect(load).not.toHaveBeenCalled()
    expect(window.__fachuanWebVitals).toBeUndefined()
  })

  it('存储不可用或动态库加载失败不影响启动', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementationOnce(() => {
      throw new DOMException('storage blocked')
    })
    await setupWebVitals()
    sessionStorage.setItem(key, '1')
    vi.doMock('web-vitals', () => { throw new Error('chunk unavailable') })
    await setupWebVitals()
    expect(window.__fachuanWebVitals).toBeUndefined()
  })

  it('并发和重复初始化只订阅一次，只保留最新数值，BFCache 恢复清空上一轮', async () => {
    type Report = (metric: Pick<Metric, 'name' | 'value'>) => void
    const subscribe = () => vi.fn<(report: Report, options: { reportAllChanges: boolean }) => void>()
    const observers = {
      onCLS: subscribe(), onFCP: subscribe(), onINP: subscribe(), onLCP: subscribe(), onTTFB: subscribe(),
    }
    vi.doMock('web-vitals', () => observers)
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockRejectedValue(new Error('unexpected request'))
    const logSpy = vi.spyOn(console, 'log').mockImplementation(() => {})
    sessionStorage.setItem(key, '1')
    await Promise.all([setupWebVitals(), setupWebVitals()])
    await setupWebVitals()
    for (const subscribe of Object.values(observers)) {
      expect(subscribe).toHaveBeenCalledExactlyOnceWith(expect.any(Function), { reportAllChanges: true })
    }

    const report = observers.onLCP.mock.calls[0]![0]
    const raw = { name: 'LCP' as const, value: 850, id: 'ignored', entries: [{}], navigationURL: '/private' }
    report(raw)
    const first = window.__fachuanWebVitals?.()
    report({ ...raw, value: 1200 })
    observers.onCLS.mock.calls[0]![0]({ name: 'CLS', value: 0 })
    expect(first).toEqual({ LCP: 850 })
    expect(window.__fachuanWebVitals?.()).toEqual({ LCP: 1200, CLS: 0 })
    window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true }))
    expect(window.__fachuanWebVitals?.()).toEqual({})
    expect(fetchSpy).not.toHaveBeenCalled()
    expect(logSpy).not.toHaveBeenCalled()
  })
})
