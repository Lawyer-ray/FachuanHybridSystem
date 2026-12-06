// @vitest-environment jsdom
/**
 * 非诉线 C · 常年顾问工作台（整屏装配）。
 *
 * 这一屏的每个数字都要求「能追到源头」，所以这里不测排版，只钉数据口径与两处
 * 真机翻车点：
 *
 * 1. **起止日以合同字段为准，字段空着才回落到合同名里的区间**，并标「名称推断」。
 *    实测 70 份顾问合同有 27 份 `end_date` 为空——只看字段整屏就只剩空态；
 *    但名称不是合同要素，推断来的日期必须在界面上说清楚。
 * 2. **页顶周期轴画得出来时，卡内不再补第二条进度条**（`topBarShown` 判据取自
 *    `canDrawTermBar(deal.from, deal.to)`，只认合同字段）。两处口径一旦分叉，
 *    页面上会同时出现两条服务期横条。
 * 3. 没数据就出空态（「未设置」/「—」/「合同文件夹里还没有事项」），不拿像真的
 *    数字顶上——工时与配额那两块假数据就是这样下线的。
 */
import type { ComponentProps } from 'react'
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { AdvisorWorkbench } from './AdvisorWorkbench'
import type { ServiceItem } from './ServiceItemStream'
import type { WorkbenchDeal } from '../../types'

function deal(over: Partial<WorkbenchDeal> = {}): WorkbenchDeal {
  return {
    id: 318,
    lit: false,
    caseType: 'advisor',
    client: '某某银行股份有限公司',
    ctype: '非诉',
    no: '',
    amount: null,
    amountNum: null,
    fee: '',
    from: '',
    to: '',
    daysLeft: null,
    status: 'active',
    statusLabel: '在办',
    specified: '',
    isFiled: false,
    filingNo: '',
    oaUrl: '',
    oaGuid: '',
    customTerms: '',
    parties: { client: '', other: '' },
    partiesAll: [],
    team: [],
    primaryPhone: '',
    caseCount: 0,
    work: [],
    riskRate: null,
    stages: [],
    primary: '',
    lawFirm: '',
    totalReceived: null,
    totalInvoiced: null,
    unpaid: null,
    payments: [],
    payRecords: [],
    supps: [],
    ...over,
  }
}

function item(over: Partial<ServiceItem> = {}): ServiceItem {
  return { date: '2026-03-05', kind: '咨询', title: '合同审查', status: 'done', ...over }
}

function setup(over: Partial<ComponentProps<typeof AdvisorWorkbench>> = {}) {
  return render(<AdvisorWorkbench deal={deal()} items={[]} today="2026-11-20" {...over} />)
}

/**
 * 汇总条里某一格的数值格（label 的兄弟节点）。
 *
 * 「累计事项」这类文案在续签卡的信号格里也有一份，所以先按 `truncate` 认准汇总条
 * 的标签格（`StatCell` 的标签是唯一带 truncate 的那个），再取它的兄弟节点。
 */
function stat(label: string): HTMLElement {
  const labelEl = screen.getAllByText(label).find((el) => el.className.includes('truncate'))
  const value = labelEl?.parentElement?.lastElementChild
  if (!(value instanceof HTMLElement)) throw new Error(`汇总条里没有「${label}」这一格`)
  return value
}

describe('AdvisorWorkbench：服务期口径', () => {
  it('合同起止日齐全时按合同算，卡内不再补第二条进度条', () => {
    const { container } = setup({ deal: deal({ from: '2026-01-01', to: '2026-12-31' }) })

    expect(stat('合同剩余').textContent).toBe('41 天')
    expect(stat('合同剩余').className).toContain('text-status-yellow-fg')
    expect(stat('服务期已用').textContent).toBe('323/364 天')
    // 页顶周期轴已在画：卡里那条横条必须消失，但文字读数留着
    expect(screen.queryByRole('img')).toBeNull()
    expect(screen.getByText('已用 323 天 / 共 364 天')).toBeTruthy()
    expect(container.textContent).not.toContain('名称推断')
  })

  it('到期日空着而合同名里写了区间时，回落到名称并标「名称推断」', () => {
    const { container } = setup({
      deal: deal({
        from: '2026-04-28',
        to: '',
        client: '某某酒店管理公司2026-2027顾问专项（2026年4月28日至2027年4月27日）',
      }),
      items: [item(), item({ date: '2026-06-01' }), item({ date: '2026-07-09' })],
    })

    // 起始日来自合同字段、到期日来自名称 → 必须挂标签说明哪个是推断来的
    expect(screen.getByText('名称推断')).toBeTruthy()
    expect(container.textContent).toContain('2026-04-28 → 2027-04-27')
    expect(stat('服务期已用').textContent).toBe('206/364 天')
    // 页顶轴画不出来（合同缺一端）：卡内这条进度条要顶上去兜底
    expect(screen.getByRole('img', { name: '年度服务期已用 206 天，共 364 天' })).toBeTruthy()
  })

  it('起止日全空且名称里也没有区间：只剩空态，不编数字', () => {
    const { container } = setup()

    expect(stat('合同剩余').textContent).toBe('未设置')
    expect(stat('服务期已用').textContent).toBe('—')
    expect(stat('交付率').textContent).toBe('—')
    expect(screen.getByText('未设置到期日')).toBeTruthy()
    // 没有 term 就没有横条（也不画页顶轴的替身）
    expect(screen.queryByRole('img')).toBeNull()
    // 连月份轴都算不出来（`termMonths` 空）→ 柱图区出建目录的指引
    expect(container.textContent).toContain('还没有可统计的事项。')
  })

  it('已届满时「合同剩余」写「已届满」并转红', () => {
    setup({ deal: deal({ from: '2025-01-01', to: '2025-12-31' }) })

    expect(stat('合同剩余').textContent).toBe('已届满')
    expect(stat('合同剩余').className).toContain('text-status-red-fg')
  })
})

describe('AdvisorWorkbench：事项量与交付率', () => {
  it('交付率低于 80% 转黄、有未交付时「待交付」也转黄，续签建议随之转「暂缓」', () => {
    setup({
      deal: deal({ from: '2026-01-01', to: '2026-12-31', amountNum: 10000 }),
      items: [item(), item(), item({ status: 'doing' }), item({ status: 'todo' })],
    })

    expect(stat('累计事项').textContent).toBe('4 项')
    expect(stat('交付率').textContent).toBe('50%')
    expect(stat('交付率').className).toContain('text-status-yellow-fg')
    expect(stat('待交付').textContent).toBe('2 项')
    expect(stat('待交付').className).toContain('text-status-yellow-fg')
    // 50% < 60%：服务没跑起来，建议先复盘而不是涨价
    expect(screen.getByText('暂缓续签')).toBeTruthy()
  })

  it('全部交付时交付率 100%（green）且「待交付」0 项不带语气色', () => {
    setup({
      deal: deal({ from: '2026-01-01', to: '2026-12-31', amountNum: 10000 }),
      items: [item(), item({ date: '2026-09-01' })],
    })

    expect(stat('交付率').textContent).toBe('100%')
    expect(stat('交付率').className).toContain('text-status-green-fg')
    expect(stat('待交付').textContent).toBe('0 项')
    expect(stat('待交付').className).not.toContain('text-status-yellow-fg')
    expect(stat('待交付').className).toContain('text-foreground')
  })

  it('有服务期但一件事项都没有时，柱子全空且不冒充峰值，续签建议说「服务量偏低」', () => {
    const { container } = setup({ deal: deal({ from: '2026-01-01', to: '2026-12-31' }) })

    expect(stat('累计事项').textContent).toBe('0 项')
    // 0 项算不出交付率：给破折号而不是 0%（0% 会被读成「一项都没交」）
    expect(stat('交付率').textContent).toBe('—')
    expect(screen.getByText('合同文件夹里还没有事项')).toBeTruthy()
    // 服务期覆盖 12 个自然月，所以柱子还在（不是空态盒），只是全是 0
    expect(screen.getAllByTitle(/ · 0 项$/)).toHaveLength(12)
    expect(container.textContent).not.toContain('峰值')
    expect(container.textContent).toContain('服务量偏低')
  })

  it('合同没到期日时续签卡出空态（剩余天数算不出来，「该不该续签」就是猜）', () => {
    const { container } = setup()

    expect(container.textContent).toContain('无法计算剩余天数')
    expect(container.textContent).not.toContain('暂缓续签')
  })
})
