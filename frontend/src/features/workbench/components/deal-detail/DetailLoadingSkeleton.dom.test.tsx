// @vitest-environment jsdom
/**
 * DetailLoadingSkeleton（详情页同形骨架）单测。
 *
 * 锁的是换掉 LoadingBlock 之后不能丢的几件事：
 * 1. 外层 `aria-busy="true"` 且保留 `role="status"` + `aria-live="polite"` 播报；
 *    三个变体文案与原 LoadingBlock 一致（旧测试照旧能找到同一句）；
 * 2. 装饰块（灰条 / 卡片壳）全部 `aria-hidden`，且不再有任何转圈 spinner；
 * 3. 高度与真页同源（min-h 用 --app-vh），不硬编码色值 / 任意字号 / 任意圆角；
 * 4. `visual={false}`（300ms 门槛内）只留同底色空容器与 sr-only 播报，不画灰块。
 */
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { DetailLoadingSkeleton, type DetailSkeletonVariant } from './DetailLoadingSkeleton'

const VARIANTS: Array<[DetailSkeletonVariant, string]> = [
  ['deal', '正在加载委托…'],
  ['nonlit', '正在加载项目…'],
  ['case', '正在加载案件…'],
]

describe('DetailLoadingSkeleton', () => {
  it.each(VARIANTS)('%s：外框 aria-busy + 播报文案「%s」靠 sr-only 给读屏', (variant, text) => {
    const { container } = render(<DetailLoadingSkeleton variant={variant} />)
    const root = container.querySelector(`[data-detail-skeleton="${variant}"]`) as HTMLElement
    expect(root).toBeTruthy()
    expect(root.getAttribute('aria-busy')).toBe('true')
    // 高度与真页同源：一屏减页头，数据到位换真内容时不纵向跳
    expect(root.className).toContain('min-h-[calc(var(--app-vh)*100-100px)]')

    const status = screen.getByRole('status')
    expect(status.getAttribute('aria-live')).toBe('polite')
    expect(status.className).toContain('sr-only')
    expect(status.textContent).toBe(text)
  })

  it('装饰块全 aria-hidden，且没有转圈 spinner / 可见加载文案', () => {
    const { container } = render(<DetailLoadingSkeleton variant="deal" />)
    const visual = container.querySelector('[data-detail-skeleton-visual]') as HTMLElement
    expect(visual.getAttribute('aria-hidden')).toBe('true')

    const blocks = container.querySelectorAll('[data-slot="skeleton"]')
    expect(blocks.length).toBeGreaterThan(10)
    for (const block of blocks) {
      expect(block.getAttribute('aria-hidden')).toBe('true')
      expect(block.className).toContain('animate-pulse')
      expect(block.className).toContain('motion-reduce:animate-none')
    }
    expect(container.querySelector('.animate-spin')).toBeNull()
    expect(container.textContent).toBe('正在加载委托…')
  })

  it('两个说明栏块：左主列 2 张卡 + 右事实栏 2 张卡（总宽度/留白同 DealDocLayout 断点）', () => {
    const { container } = render(<DetailLoadingSkeleton variant="nonlit" />)
    const visual = container.querySelector('[data-detail-skeleton-visual]') as HTMLElement
    const columns = visual.querySelectorAll(':scope > div:last-child > div')
    expect(columns).toHaveLength(2)
    expect(columns[0]?.querySelectorAll('section').length).toBe(0)
    expect(visual.className).not.toContain('animate-spin')
    expect(visual.querySelectorAll('.rounded-panel.border').length).toBeGreaterThanOrEqual(4)
  })

  it('不用硬编码色值 / 任意字号 / 任意圆角', () => {
    for (const [variant] of VARIANTS) {
      const { container, unmount } = render(<DetailLoadingSkeleton variant={variant} />)
      expect(container.innerHTML).not.toMatch(/text-\[\d/)
      expect(container.innerHTML).not.toMatch(/rounded-(?:[a-z]-)?\[\d/)
      expect(container.innerHTML).not.toMatch(/#[0-9a-fA-F]{3,6}/)
      unmount()
    }
  })

  it('visual=false（300ms 门槛内）：保留外框与播报，但不画灰块', () => {
    const { container } = render(<DetailLoadingSkeleton variant="case" visual={false} />)
    const root = container.querySelector('[data-detail-skeleton="case"]') as HTMLElement
    expect(root.getAttribute('aria-busy')).toBe('true')
    expect(root.className).toContain('min-h-[calc(var(--app-vh)*100-100px)]')
    expect(container.querySelector('[data-detail-skeleton-visual]')).toBeNull()
    expect(container.querySelectorAll('[data-slot="skeleton"]')).toHaveLength(0)
    expect(screen.getByRole('status').textContent).toBe('正在加载案件…')
  })
})
