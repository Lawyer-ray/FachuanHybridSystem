// @vitest-environment jsdom
/**
 * 新建项目对话框（新版）的判据。
 *
 * 钉住的是「一句话录项目」这条主线的行为，而不是实现细节：
 * 1. 项目名里的当事人 / 案由被认出来并渲染成「我方 / 对方」两行；
 * 2. 类型 chip 点一下就换选中态（并且这是**手选**，之后不被名称推断覆盖）；
 * 3. 只有风险模式才展开「收费条款」textarea（固定收费不展开）；
 * 4. 当事人为空、金额为空也能提交（不许因为「没填完」把创建按钮锁住）；
 * 5. 利冲预查防抖 600ms、按名缓存——打一行字只查一次，之后不再重查。
 *
 * 副作用全部是注入的 props，所以这里断言的也是「对话框有没有按契约调用注入方」，
 * 不发任何真实请求。案由词库与客户检索是既有接口，mock 掉。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  listCauseDictionary: vi.fn(),
  searchClientSuggestions: vi.fn(),
  searchCauseSuggestions: vi.fn(),
  onSubmit: vi.fn(),
  onCheckConflicts: vi.fn(),
}))

vi.mock('../../api/project-name', () => ({
  listCauseDictionary: api.listCauseDictionary,
  searchClientSuggestions: api.searchClientSuggestions,
  searchCauseSuggestions: api.searchCauseSuggestions,
}))

import { NewProjectDialog } from './NewProjectDialog'

function wrap(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}

const NAME = '甲商贸诉乙实业买卖合同纠纷'  // privacy-allow 虚构案名

beforeEach(() => {
  vi.clearAllMocks()
  // 案由词库只给「买卖合同纠纷」：解析才能把「乙实业」和案由切开
  api.listCauseDictionary.mockResolvedValue(['买卖合同纠纷'])
  api.searchClientSuggestions.mockResolvedValue([])
  api.searchCauseSuggestions.mockResolvedValue([])
  api.onSubmit.mockResolvedValue(undefined)
  api.onCheckConflicts.mockResolvedValue({
    verdict: 'none',
    advice: '',
    total: 0,
    hits: [],
    degraded_reason: null,
  })
})

describe('NewProjectDialog', () => {
  it('输入项目名后出现「我方 / 对方」当事人 chip 与案由 chip', async () => {
    wrap(<NewProjectDialog open onOpenChange={vi.fn()} />)

    fireEvent.change(screen.getByLabelText('项目名称'), { target: { value: NAME } })

    expect(await screen.findByText('我方')).toBeTruthy()
    expect(screen.getByText('对方')).toBeTruthy()
    // 行标签是「我方 / 对方」；名字本身在项目名输入框的解析标签里也有一份，所以只数条数
    await waitFor(() => expect(screen.getAllByText('乙实业').length).toBeGreaterThan(0))
    expect(screen.getAllByText('甲商贸').length).toBeGreaterThan(0)
    expect(screen.getAllByText('买卖合同纠纷').length).toBeGreaterThan(0)
  })

  it('点类型 chip 改变选中态', () => {
    wrap(<NewProjectDialog open onOpenChange={vi.fn()} />)

    const civil = screen.getByRole('button', { name: '民商事' })
    const criminal = screen.getByRole('button', { name: '刑事' })
    expect(civil.getAttribute('aria-pressed')).toBe('true')
    expect(criminal.getAttribute('aria-pressed')).toBe('false')

    fireEvent.click(criminal)

    expect(criminal.getAttribute('aria-pressed')).toBe('true')
    expect(civil.getAttribute('aria-pressed')).toBe('false')
  })

  it('选「全风险」后展开收费条款 textarea', () => {
    wrap(<NewProjectDialog open onOpenChange={vi.fn()} />)

    // 固定收费（默认）不需要谈比例条款，不展开
    expect(document.querySelector('textarea')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: '全风险收费' }))

    expect(document.querySelector('textarea')).not.toBeNull()
    expect(screen.getByPlaceholderText(/按实际收款金额/)).toBeTruthy()
  })

  it('当事人为空、金额为空也能提交（parties 为空数组）', async () => {
    const onOpenChange = vi.fn()
    wrap(<NewProjectDialog open onOpenChange={onOpenChange} onSubmit={api.onSubmit} />)

    // 没有「诉」的句子 → 认不出当事人，照旧允许创建
    fireEvent.change(screen.getByLabelText('项目名称'), { target: { value: '某公司常法顾问项目' } })
    fireEvent.click(screen.getByRole('button', { name: /创建项目/ }))

    await waitFor(() => expect(api.onSubmit).toHaveBeenCalledTimes(1))
    const [payload] = api.onSubmit.mock.calls[0] ?? []
    expect(payload?.name).toBe('某公司常法顾问项目')
    expect(payload?.parties).toEqual([])
    expect(payload?.fixedAmount).toBeNull()
    expect(payload?.riskRate).toBeNull()
    expect(payload?.customTerms).toBe('')
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })

  it('onCheckConflicts 按立场分组各查一次（我方/对方结论相反，不能混批），之后按名缓存不重查', async () => {
    vi.useFakeTimers()
    try {
      wrap(<NewProjectDialog open onOpenChange={vi.fn()} onCheckConflicts={api.onCheckConflicts} />)

      fireEvent.change(screen.getByLabelText('项目名称'), { target: { value: NAME } })
      // 先让案由词库的 promise 落地，否则「乙实业」后面还挂着案由
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })

      // 400ms 时还不到防抖窗口，不许提前发请求
      await act(async () => {
        await vi.advanceTimersByTimeAsync(400)
      })
      expect(api.onCheckConflicts).not.toHaveBeenCalled()

      await act(async () => {
        await vi.advanceTimersByTimeAsync(200)
      })
      // 两个名字分属两侧 → 两个批次；同一批里只能有一侧的名字
      expect(api.onCheckConflicts).toHaveBeenCalledTimes(2)
      const calls = api.onCheckConflicts.mock.calls as unknown as [string[], string][]
      const bySide = new Map(calls.map(([names, side]) => [side, names]))
      expect(bySide.get('PRINCIPAL')).toEqual(['甲商贸'])
      expect(bySide.get('OPPOSING')).toEqual(['乙实业'])

      // 再走一个窗口：查过的名字不再重查
      await act(async () => {
        await vi.advanceTimersByTimeAsync(600)
      })
      expect(api.onCheckConflicts).toHaveBeenCalledTimes(2)
    } finally {
      vi.useRealTimers()
    }
  })

  it('利冲查成后 chip 上出现带条数的徽标，点开是结论 + 命中列表 + 免责行', async () => {
    api.onCheckConflicts.mockResolvedValue({
      verdict: 'block',
      advice: '命中在办案件，先别立项',
      total: 2,
      degraded_reason: null,
      hits: [
        {
          role: '本所客户',
          project_name: '某某借款案',
          project_no: 'OA0001',
          customer_name: '乙实业',
          status: '在办中',
          status_open: true,
          manager_name: '王律师',
          relation: '被告',
          apptype: '诉讼',
          card_no: '',
        },
        {
          role: '案中他方',
          project_name: '某某买卖案',
          project_no: 'OA0002',
          customer_name: '甲商贸',
          status: '已结案',
          status_open: false,
          manager_name: '李律师',
          relation: '原告',
          apptype: '诉讼',
          card_no: '',
        },
      ],
    })
    wrap(<NewProjectDialog open onOpenChange={vi.fn()} onCheckConflicts={api.onCheckConflicts} />)

    fireEvent.change(screen.getByLabelText('项目名称'), { target: { value: NAME } })

    // 两个当事人各一个徽标，文案带命中条数
    const badges = await screen.findAllByRole('button', { name: '冲突 2' }, { timeout: 3000 })
    const [first] = badges
    expect(first).toBeTruthy()
    fireEvent.click(first!)

    expect(screen.getByText('命中在办案件，先别立项')).toBeTruthy()
    expect(screen.getByText('某某借款案')).toBeTruthy()
    expect(screen.getByText('OA0001')).toBeTruthy()
    expect(screen.getByText('预查结果，正式结论以 OA 立项申请里的利冲审批为准')).toBeTruthy()
  })

  it('利冲没查成时徽标只说「没查成」，绝不显示成「无冲突」', async () => {
    api.onCheckConflicts.mockRejectedValue(new Error('该律师尚未登录律所 OA'))
    wrap(<NewProjectDialog open onOpenChange={vi.fn()} onCheckConflicts={api.onCheckConflicts} />)

    fireEvent.change(screen.getByLabelText('项目名称'), { target: { value: NAME } })

    const badges = await screen.findAllByRole('button', { name: '没查成' }, { timeout: 3000 })
    expect(badges.length).toBeGreaterThan(0)
    expect(screen.queryByText('无冲突')).toBeNull()

    fireEvent.click(badges[0]!)
    expect(screen.getByText(/没查成：该律师尚未登录律所 OA/)).toBeTruthy()
  })

  it('手选过类型后，改项目名不再被自动推断覆盖', () => {
    wrap(<NewProjectDialog open onOpenChange={vi.fn()} />)

    // 「劳动」是明确线索 → 自动推断成劳动仲裁
    fireEvent.change(screen.getByLabelText('项目名称'), { target: { value: '张某劳动争议' } })
    expect(screen.getByRole('button', { name: '劳动仲裁' }).getAttribute('aria-pressed')).toBe('true')

    fireEvent.click(screen.getByRole('button', { name: '刑事' }))
    fireEvent.change(screen.getByLabelText('项目名称'), { target: { value: '张某劳动争议一案' } })

    expect(screen.getByRole('button', { name: '刑事' }).getAttribute('aria-pressed')).toBe('true')
    expect(screen.getByRole('button', { name: '劳动仲裁' }).getAttribute('aria-pressed')).toBe('false')
  })
})
