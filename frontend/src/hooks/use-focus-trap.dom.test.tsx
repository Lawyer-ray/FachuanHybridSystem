// @vitest-environment jsdom
/**
 * hooks/use-focus-trap 单测（jsdom）—— 模态期间的 body 滚动锁（审计 f-0005-f5）：
 * 抽屉声明 aria-modal 却不锁 body 滚动，滚轮落在遮罩上就链式滚走背后页面。
 * 锁三条契约：打开即锁 hidden、关闭还原成打开前的值、叠着开时逐个关上才解锁。
 */
import { render } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'

import { useFocusTrap } from './use-focus-trap'

function Harness({ active }: { active: boolean }) {
  const { panelRef } = useFocusTrap(active, () => {})
  return <aside ref={panelRef} role="dialog" aria-modal="true" aria-label="详情" tabIndex={-1} />
}

afterEach(() => {
  document.body.style.overflow = ''
})

describe('useFocusTrap · 模态滚动锁', () => {
  it('打开期间锁住 body 滚动，卸载后还原', () => {
    const { unmount } = render(<Harness active />)
    expect(document.body.style.overflow).toBe('hidden')
    unmount()
    expect(document.body.style.overflow).toBe('')
  })

  it('还原成打开前的值，不吞掉调用方原有的 overflow', () => {
    document.body.style.overflow = 'clip'
    const { rerender } = render(<Harness active={false} />)
    rerender(<Harness active />)
    expect(document.body.style.overflow).toBe('hidden')
    rerender(<Harness active={false} />)
    expect(document.body.style.overflow).toBe('clip')
  })

  it('两个模态叠着打开时逐个关闭，前一个还开着就不解锁', () => {
    const outer = render(<Harness active />)
    const inner = render(<Harness active />)
    inner.unmount()
    expect(document.body.style.overflow).toBe('hidden')
    outer.unmount()
    expect(document.body.style.overflow).toBe('')
  })
})
