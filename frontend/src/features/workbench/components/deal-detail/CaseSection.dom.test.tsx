// @vitest-environment jsdom
/**
 * 案件卡 DOM 门禁：
 * 1. 正文不被无关的文件夹绑定查询挡住（日志照常渲染、占位走 LoadingBlock）；
 * 2. 段头拆两层后的操作分层：[＋ 生成文书] 深色主按钮 + [办理] + ⋯（打开独立页 / 关联前序）；
 * 3. 日志 / 文件夹 / 证据是 tab 语义（role="tablist" / role="tab" / aria-selected），
 *    不再和操作按钮挤在同一行；
 * 4. 状态徽标走 StatusBadge（不再手写蓝点）。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({ getCaseFolderBinding: vi.fn() }))
vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  ...api,
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

import type { DealCase } from '../../types'
import { CASE_SECTION_VIEW_KEY_PREFIX } from './detail-domain'
import { CaseSection } from './CaseSection'

const base: DealCase = {
  id: 1, name: '某银行诉某公司借款合同纠纷', proc: '一审', prev: null, groupKey: '', groupName: '', ref: '',
  numbers: [], st: '', done: false, auth: '', auths: [], cause: '', target: null, preserv: null,
  from: '', partyRows: [], parties: [], logs: [], logReminders: [], contacts: [],
}

type ExtraProps = Partial<React.ComponentProps<typeof CaseSection>>

function renderCase(logs: DealCase['logs'], extra: ExtraProps = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <CaseSection c={{ ...base, logs }} ambiguous={false} highlighted={false} {...extra} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

// 永挂起的绑定查询：把「在途」这一帧钉住
beforeEach(() => {
  localStorage.clear()
  api.getCaseFolderBinding.mockReturnValue(new Promise(() => {}))
})

describe('CaseSection 正文不被无关的绑定查询挡住', () => {
  it('绑定查询在途：已有日志照常渲染', () => {
    renderCase([{ id: 1, when: '2025-04-02 09:00', who: '黄某', text: '收到法院送达的开庭传票', attN: 0, atts: [], rem: '', remToday: false }])
    expect(screen.getByText(/收到法院送达的开庭传票/)).toBeTruthy()
    expect(screen.queryByText('正在读取案件材料…')).toBeNull()
  })
  it('日志为空且绑定在途：占位是能播报的 LoadingBlock，不先闪「还没有项目日志」', () => {
    renderCase([])
    expect(screen.getByRole('status').textContent).toContain('正在读取案件材料…')
    expect(screen.queryByText('还没有项目日志')).toBeNull()
  })
})

describe('CaseSection 段头：定位层 / 操作层分层', () => {
  it('操作层只有 生成文书（主按钮 dark）+ 办理 + ⋯；独立页挂在 ⋯ 菜单里而不是常驻箭头', async () => {
    const onDraft = vi.fn()
    const onOpenActions = vi.fn()
    const { container } = renderCase([], {
      projectId: 477,
      onDraft,
      onOpenActions,
      onLinkPrevious: vi.fn(),
      showLineageHint: true,
    })

    const draft = screen.getByRole('button', { name: '＋ 生成文书' })
    expect(draft.className).toContain('bg-foreground')
    fireEvent.click(draft)
    expect(onDraft).toHaveBeenCalledWith(1)

    fireEvent.click(screen.getByRole('button', { name: '办理' }))
    expect(onOpenActions).toHaveBeenCalledWith({ id: 1, label: '一审', numbers: [] })

    // 独立页链接不再常驻在操作行
    expect(container.querySelector('a[href="/projects/477/cases/1"]')).toBeNull()

    // Radix 下拉由 pointerDown 打开
    fireEvent.pointerDown(screen.getByRole('button', { name: '更多案件操作' }), {
      button: 0,
      ctrlKey: false,
      pointerType: 'mouse',
    })
    const menu = await screen.findByRole('menu')
    const link = within(menu).getByRole('menuitem', { name: '打开案件独立页' })
    expect(link.getAttribute('href')).toBe('/projects/477/cases/1')
    expect(within(menu).getByRole('menuitem', { name: '关联前序案件' })).toBeTruthy()
  })

  it('状态徽标走 StatusBadge（在办 / 已结），不再手写蓝点', () => {
    const { container, rerender } = renderCase([])
    expect(screen.getByText('在办')).toBeTruthy()
    expect(container.querySelector('.bg-status-blue')).toBeNull()

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    rerender(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <CaseSection c={{ ...base, done: true }} ambiguous={false} highlighted={false} />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    expect(screen.getByText('已结')).toBeTruthy()
  })
})

describe('CaseSection 视图切换：tab 语义 + ＋ 记日志在右侧', () => {
  it('日志 / 文件夹 / 证据是 role=tab + aria-selected，切到「证据」tabpanel 跟着换', () => {
    renderCase([])
    const tablist = screen.getByRole('tablist', { name: '案件内容视图' })
    const tabs = within(tablist).getAllByRole('tab')
    expect(tabs.map((t) => t.textContent)).toEqual(['日志', '文件夹', '证据'])
    expect(within(tablist).getByRole('tab', { name: '日志' }).getAttribute('aria-selected')).toBe('true')
    expect(within(tablist).getByRole('tab', { name: '证据' }).getAttribute('aria-selected')).toBe('false')

    fireEvent.click(within(tablist).getByRole('tab', { name: '证据' }))
    expect(within(tablist).getByRole('tab', { name: '证据' }).getAttribute('aria-selected')).toBe('true')
    expect(screen.getByRole('tabpanel', { name: '证据' })).toBeTruthy()
  })

  it('「＋ 记日志」在 tab 行里（仍是按钮，文案不变），点开卡内输入行', () => {
    renderCase([])
    const logBtn = screen.getByRole('button', { name: '＋ 记日志' })
    fireEvent.click(logBtn)
    expect(screen.getByPlaceholderText(/记一句/)).toBeTruthy()
  })

  it('三视图选择记在 localStorage（带 schema 版本）：切到「文件夹」后重挂载仍是「文件夹」', () => {
    const first = renderCase([])
    fireEvent.click(within(first.container).getByRole('tab', { name: '文件夹' }))
    expect(localStorage.getItem(CASE_SECTION_VIEW_KEY_PREFIX + '1')).toBe('folder')
    first.unmount()

    // 重新挂载（模拟刷新 / 切走再回来）：默认会回日志，但记忆应该让它停在文件夹
    renderCase([])
    const tablist = screen.getByRole('tablist', { name: '案件内容视图' })
    expect(within(tablist).getByRole('tab', { name: '文件夹' }).getAttribute('aria-selected')).toBe('true')
    expect(within(tablist).getByRole('tab', { name: '日志' }).getAttribute('aria-selected')).toBe('false')
  })

  it('localStorage 里存了脏值（/旧版本）：回落默认视图日志，不报错', () => {
    localStorage.setItem(CASE_SECTION_VIEW_KEY_PREFIX + '1', 'bogus-view')
    renderCase([])
    const tablist = screen.getByRole('tablist', { name: '案件内容视图' })
    expect(within(tablist).getByRole('tab', { name: '日志' }).getAttribute('aria-selected')).toBe('true')
    expect(screen.getByRole('tabpanel', { name: '日志' })).toBeTruthy()
  })
})
