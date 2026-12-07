import { describe, expect, it } from 'vitest'

import { cn } from './utils'

/**
 * 回归护栏：`cn()` 不能把字号令牌吃掉。
 *
 * 2026-12-06 的真机事故：8 档字号从任意值（`text-[10px]`）改成语义名（`text-micro`）
 * 之后，`tailwind-merge` 不认识这些名字，把它们归进「文字颜色」组；同一元素只要还有
 * 一个真颜色类，两者就判为冲突、后出现的赢 —— **字号整条被丢弃**，整页回退成继承的
 * 16px（用户看到的就是"字号集体偏大"），而且构建/lint/类型检查全绿，没有任何报错。
 *
 * 这组用例就是那条护栏：任何一个字号令牌与颜色类同时出现时，两者都必须留下。
 */
describe('cn：设计标尺令牌与 tailwind-merge', () => {
  const sizes = ['micro', 'meta', 'small', 'body', 'lead', 'title', 'display', 'hero'] as const
  const colors = ['text-foreground', 'text-muted-foreground', 'text-secondary-foreground', 'text-status-red-fg']

  it.each(sizes)('字号令牌 text-%s 与颜色类共存时不会被吃掉', (size) => {
    for (const color of colors) {
      const out = cn(`text-${size}`, color)
      expect(out).toContain(`text-${size}`)
      expect(out).toContain(color)
    }
  })

  it('颜色类顺序颠倒也不影响字号存活', () => {
    expect(cn('text-muted-foreground', 'text-meta')).toContain('text-meta')
  })

  it('同一组内仍然正常去重（真字号冲突只留后一个）', () => {
    // 两个字号令牌同时出现时，tailwind-merge 的「后者赢」语义要照旧成立
    expect(cn('text-body', 'text-meta')).toBe('text-meta')
    // 两个颜色类同理
    expect(cn('text-foreground', 'text-muted-foreground')).toBe('text-muted-foreground')
  })

  it('真实卡片徽标的组合（本次事故原样复现）', () => {
    const out = cn(
      'min-w-0 max-w-[14ch] truncate rounded-tag border px-1 text-micro font-medium leading-[15px]',
      'border-border bg-secondary text-secondary-foreground',
    )
    expect(out).toContain('text-micro')
    expect(out).toContain('text-secondary-foreground')
  })
})
