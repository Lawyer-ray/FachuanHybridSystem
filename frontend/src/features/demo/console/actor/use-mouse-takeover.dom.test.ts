// @vitest-environment jsdom
/**
 * 「真鼠标接管」这条策略（jsdom）。
 *
 * 2026-12-05 主办方现场反馈之后，`MOUSE_TAKEOVER` 被改成默认 **false**：讲台上一只路过的
 * 鼠标或主持人手滑一下，整幕就停在中途，而「已暂停」之后按 ▶ 是**往下翻一幕**（不是续播）
 * ——误触一下就把这一幕剩下的拍全废掉。
 *
 * 所以这里只钉一条**不许被悄悄改回去**的约定：默认既不判接管、也不挂
 * `pointermove` / `pointerdown` 监听。谁哪天把开关翻回 `true`，这两条会当场红，
 * 逼他回来看这段原因（而不是等下次上台才发现）。
 *
 * ⚠ 已知缺口（见交付报告）：`MOUSE_TAKEOVER` 是模块级常量，开关打开后那 5 条判定
 * （触控豁免 / 首次位移只记起点 / 位移阈值 40px / 幕布在屏上时豁免）在**不改源码**的前提下
 * 一行都执行不到，因此这些分支本文件覆盖不了。
 */
import { renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { useMouseTakeover } from './use-mouse-takeover'

afterEach(() => {
  vi.restoreAllMocks()
})

describe('useMouseTakeover', () => {
  it('默认不听鼠标：大幅位移 + 按下都不判「人来接管了」', () => {
    const onTakeover = vi.fn()
    renderHook(() => useMouseTakeover({ onTakeover, suspended: { current: null } }))

    window.dispatchEvent(new MouseEvent('pointermove', { clientX: 0, clientY: 0 }))
    window.dispatchEvent(new MouseEvent('pointermove', { clientX: 900, clientY: 700 }))
    window.dispatchEvent(new MouseEvent('pointerdown'))

    expect(onTakeover).not.toHaveBeenCalled()
  })

  it('默认连监听都不挂（开关是源码里的 MOUSE_TAKEOVER，不是运行时参数）', () => {
    const addEventListener = vi.spyOn(window, 'addEventListener')
    renderHook(() => useMouseTakeover({ onTakeover: vi.fn(), suspended: { current: null } }))

    const types = addEventListener.mock.calls.map(([type]) => type)
    expect(types).not.toContain('pointermove')
    expect(types).not.toContain('pointerdown')
  })
})
