// @vitest-environment jsdom
/**
 * 剧本每拍倍速的默认值。
 *
 * 为什么值得单测：台上「快慢」只有这一个开关，而它**不看 localStorage**（演示栈固定 2×）——
 * 鼠标点过 0.5× 的人不该把那台机器的浏览器永久改慢，屏幕上又看不出来。
 */

import { afterEach, describe, expect, it, vi } from 'vitest'

const atPort = (port: string) => {
  const original = window.location
  Object.defineProperty(window, 'location', { value: { ...original, port }, configurable: true })
  return () => Object.defineProperty(window, 'location', { value: original, configurable: true })
}

describe('initialActorSpeed', () => {
  afterEach(() => {
    window.localStorage.clear()
    vi.resetModules()
  })

  it('演示栈（5095/5092）固定 2×，localStorage 写了也不听', async () => {
    window.localStorage.setItem('fachuan.demo.actor.speed', '0.5')
    const restore = atPort('5095')
    try {
      const { initialActorSpeed } = await import('./useActor')
      expect(initialActorSpeed()).toBe(2)
    } finally {
      restore()
    }
  })

  it('非演示栈读 localStorage（开发时能自己调节奏）', async () => {
    window.localStorage.setItem('fachuan.demo.actor.speed', '1.5')
    const restore = atPort('5090')
    try {
      const { initialActorSpeed } = await import('./useActor')
      expect(initialActorSpeed()).toBe(1.5)
    } finally {
      restore()
    }
  })

  it('非演示栈没存过 / 存了垃圾 → 1×', async () => {
    const restore = atPort('5090')
    try {
      const { initialActorSpeed } = await import('./useActor')
      expect(initialActorSpeed()).toBe(1)
      window.localStorage.setItem('fachuan.demo.actor.speed', 'abc')
      vi.resetModules()
      const again = await import('./useActor')
      expect(again.initialActorSpeed()).toBe(1)
    } finally {
      restore()
    }
  })
})
