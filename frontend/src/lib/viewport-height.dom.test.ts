// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  APP_VH_VAR,
  applyViewportHeight,
  installViewportHeightSync,
  readViewportHeight,
} from './viewport-height'

afterEach(() => {
  document.documentElement.style.removeProperty(APP_VH_VAR)
  vi.restoreAllMocks()
})

describe('applyViewportHeight', () => {
  it('把视口高度折算成百分之一视口高的像素值写入根元素', () => {
    expect(applyViewportHeight(615)).toBe(true)
    expect(document.documentElement.style.getPropertyValue(APP_VH_VAR)).toBe('6.15px')
  })

  it('非法高度（0 / 负数 / NaN）不写坏变量', () => {
    expect(applyViewportHeight(0)).toBe(false)
    expect(applyViewportHeight(-1)).toBe(false)
    expect(applyViewportHeight(Number.NaN)).toBe(false)
    expect(document.documentElement.style.getPropertyValue(APP_VH_VAR)).toBe('')
  })
})

describe('readViewportHeight', () => {
  it('优先 innerHeight；innerHeight=0 时退到 clientHeight', () => {
    vi.spyOn(window, 'innerHeight', 'get').mockReturnValue(615)
    expect(readViewportHeight()).toBe(615)
    vi.spyOn(window, 'innerHeight', 'get').mockReturnValue(0)
    vi.spyOn(document.documentElement, 'clientHeight', 'get').mockReturnValue(572)
    expect(readViewportHeight()).toBe(572)
  })
})

describe('installViewportHeightSync', () => {
  it('立即同步一次，并在 resize 后重算', () => {
    vi.spyOn(window, 'innerHeight', 'get').mockReturnValue(615)
    const dispose = installViewportHeightSync()
    expect(document.documentElement.style.getPropertyValue(APP_VH_VAR)).toBe('6.15px')

    vi.spyOn(window, 'innerHeight', 'get').mockReturnValue(400)
    window.dispatchEvent(new Event('resize'))
    expect(document.documentElement.style.getPropertyValue(APP_VH_VAR)).toBe('4px')

    dispose()
    vi.spyOn(window, 'innerHeight', 'get').mockReturnValue(300)
    window.dispatchEvent(new Event('resize'))
    // 卸载后不再写
    expect(document.documentElement.style.getPropertyValue(APP_VH_VAR)).toBe('4px')
  })
})
