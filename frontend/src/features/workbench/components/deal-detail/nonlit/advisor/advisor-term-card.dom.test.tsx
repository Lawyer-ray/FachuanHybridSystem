// @vitest-environment jsdom
/**
 * 常年顾问「服务期与工作量」卡的两种取值面。
 *
 * 钉的三条约定（都是真机上会看错的地方）：
 *
 * 1. **同一事实不画两遍**：页顶周期轴（`NonLitTermBar`）画得出来时，本卡不再补第二条
 *    进度条（`topBarShown`）——两条高度差 1px（9 / 8），读者会先去找它俩的差别。
 *    `topBarShown=true` 时**必须**没有 `role="img"` 那条横条，但文字读数要留着。
 * 2. **假的服务期比没有服务期更误导**：`term === null`（合同没填起止日）时不准画进度条、
 *    不准编一个百分比，只准说「未设置到期日」+ 缺字段的那句解释。
 * 3. **峰值只重音一次**：柱图只在最高的那根上标数值；全零时既没有峰值也没有标注
 *    （0 项与「柱子被裁掉」必须能分开，所以零柱固定 2px 而不是 0）。
 *
 * 到期日「名称推断」必须挂标签（名字不是合同要素字段），这条也在这里锁住。
 */
import type { ComponentProps } from 'react'
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { AdvisorTermCard } from './advisor-term-card'
import type { MonthBar, TermProgress } from './advisor-domain'

function term(over: Partial<TermProgress> = {}): TermProgress {
  return { contractDays: 364, usedDays: 323, remainDays: 41, pct: 89, expired: false, notStarted: false, ...over }
}

function bar(month: string, count: number, ratio: number): MonthBar {
  return { month, label: `${Number(month.slice(5))}月`, count, ratio }
}

function setup(over: Partial<ComponentProps<typeof AdvisorTermCard>> = {}) {
  return render(
    <AdvisorTermCard term={term()} bars={[]} totalItems={0} from="2026-01-01" to="2026-12-31" {...over} />,
  )
}

describe('AdvisorTermCard：服务期读数', () => {
  it('合同没填起止日时只说「未设置到期日」，不画进度条也不编百分比', () => {
    const { container } = setup({ term: null, from: '', to: '' })

    expect(screen.getByText('未设置到期日').className).toContain('text-muted-foreground')
    expect(screen.getByText('合同未填起止日，无法计算进度')).toBeTruthy()
    // 起止日缺失时用破折号占位，不能渲染成「→ 」这种半截读数
    expect(container.textContent).toContain('— → —')
    expect(container.textContent).toContain('填上合同的起始日与到期日后，这里会显示服务期进度与续签窗口。')
    // 没有 term 就没有横条：一个假的服务期比没有服务期更误导
    expect(screen.queryByRole('img')).toBeNull()
  })

  it('服务期内：给剩余/总天数、已用天数与百分比，横条日期读数带 aria-label', () => {
    setup()

    expect(screen.getByText('剩 41 天 / 364 天').className).toContain('text-status-yellow-fg')
    expect(screen.getByText('已用 323 天 / 共 364 天')).toBeTruthy()
    expect(screen.getByRole('img', { name: '年度服务期已用 323 天，共 364 天' })).toBeTruthy()
    expect(screen.getByText('89%')).toBeTruthy()
    expect(screen.getByText('剩 41 天')).toBeTruthy()
  })

  it('剩余天数 ≥ 90 天时不预警（green），< 90 天才转黄', () => {
    const { unmount } = setup({ term: term({ usedDays: 59, remainDays: 305, pct: 16 }) })
    expect(screen.getByText('剩 305 天 / 364 天').className).toContain('text-status-green-fg')
    unmount()

    setup({ term: term({ remainDays: 89, usedDays: 275, pct: 76 }) })
    expect(screen.getByText('剩 89 天 / 364 天').className).toContain('text-status-yellow-fg')
  })

  it('已届满时给红语气与「服务期已结束」，不写「剩 0 天」', () => {
    const { container } = setup({ term: term({ usedDays: 364, remainDays: 0, pct: 100, expired: true }) })

    expect(screen.getByText('服务期已届满').className).toContain('text-status-red-fg')
    expect(screen.getByText('服务期已结束')).toBeTruthy()
    expect(container.textContent).not.toContain('剩 0 天')
  })

  it('topBarShown 为真时不再补第二条横条，但文字读数原样保留', () => {
    setup({ topBarShown: true })

    // 页顶周期轴已经在画这条服务期：本卡只留「已用 X 天 / 共 Y 天」
    expect(screen.queryByRole('img')).toBeNull()
    expect(screen.getByText('已用 323 天 / 共 364 天')).toBeTruthy()
    expect(screen.getByText('剩 41 天 / 364 天')).toBeTruthy()
  })

  it('到期日来自合同名称时必须挂「名称推断」标签', () => {
    const { container, unmount } = setup()
    expect(container.textContent).not.toContain('名称推断')
    unmount()

    setup({ inferredEnd: true })
    const badge = screen.getByText('名称推断')
    expect(badge.getAttribute('title')).toContain('请到「编辑项目」里补上正式到期日')
  })
})

describe('AdvisorTermCard：逐月事项数', () => {
  it('没有事项时给「合同文件夹里还没有事项」，柱图给建目录的指引', () => {
    const { container } = setup({ bars: [], totalItems: 0 })

    expect(screen.getByText('合同文件夹里还没有事项')).toBeTruthy()
    expect(container.textContent).toContain('还没有可统计的事项。')
    expect(container.textContent).toContain('2026.11.12-事项名')
  })

  it('有事项时汇总总数 / 覆盖月数 / 峰值月份，峰值柱标一次数值', () => {
    setup({
      bars: [bar('2026-01', 5, 1), bar('2026-02', 0, 0), bar('2026-03', 2, 0.4)],
      totalItems: 7,
    })

    expect(screen.getByText('共 7 项 · 分布在 2 个月 · 峰值 5 项（1月）')).toBeTruthy()
    // 峰值柱上方只有那一处数字标注
    expect(screen.getAllByText('5')).toHaveLength(1)
    // 柱高按峰值归一；标签退到基线下面单独一行（只显示月份，不重复年份）
    expect(screen.getByTitle('1月 · 5 项').style.height).toBe('100%')
    expect(screen.getByTitle('3月 · 2 项').style.height).toBe('40%')
    expect(screen.getByText('01')).toBeTruthy()
    expect(screen.getByText('03')).toBeTruthy()
  })

  it('零事项的月份仍画 2px 柱（否则「没记事项」与「柱子被裁掉」分不清）', () => {
    setup({ bars: [bar('2026-01', 3, 1), bar('2026-02', 0, 0)], totalItems: 3 })

    const zero = screen.getByTitle('2月 · 0 项')
    expect(zero.style.height).toBe('2px')
    expect(zero.className).toContain('bg-border')
    expect(screen.getByTitle('1月 · 3 项').className).toContain('bg-secondary-foreground')
  })

  it('全零时不标峰值：汇总句里既没有峰值也没有柱顶数字', () => {
    const { container } = setup({
      bars: [bar('2026-01', 0, 0), bar('2026-02', 0, 0)],
      totalItems: 4,
    })

    // 整句精确匹配：带峰值时这里会是「… · 峰值 N 项（…）」
    expect(screen.getByText('共 4 项 · 分布在 0 个月')).toBeTruthy()
    expect(container.textContent).not.toContain('峰值')
    expect(screen.getByTitle('1月 · 0 项').style.height).toBe('2px')
  })

  it('峰值并列时把月份一起列出来（不然「峰值 3 项」看不出是哪两个月）', () => {
    setup({
      bars: [bar('2026-01', 3, 1), bar('2026-02', 1, 0.34), bar('2026-03', 3, 1)],
      totalItems: 7,
    })

    expect(screen.getByText('共 7 项 · 分布在 3 个月 · 峰值 3 项（1月、3月）')).toBeTruthy()
    expect(screen.getAllByText('3')).toHaveLength(2)
  })
})
