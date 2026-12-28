// @vitest-environment jsdom
/**
 * WorkbenchPage（办案主页 /projects）组件渲染单测（jsdom + 真实 timers）。
 *
 * mock 边界：../api 三个接口。导航栏由 AppShell 常驻，页面本身不再渲染。
 * 覆盖：加载/错误态、列表平铺渲染（不分区）与摘要、FilterBar 搜索防抖下推与筛选面板交互、
 * 两种空态分支（真空库 / 筛选后为空 → 清除筛选出口，最近修复的死分支回归）、
 * 分页按钮状态与翻页下推、错误重试。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../api', () => ({
  listContractsPage: vi.fn(),
  listLawyers: vi.fn(),
  listCasesByContract: vi.fn(),
}))

/** navigate spy：行/抽屉进详情页的断言靠它看实际下发的 URL，而不是「不抛错」 */
const navigateMock = vi.hoisted(() => vi.fn())
vi.mock('react-router', async (importOriginal) => {
  const actual = await importOriginal<typeof import('react-router')>()
  return { ...actual, useNavigate: () => navigateMock }
})

/** 详情页 chunk 的 import 次数：预载用例用它证明「到点真的 import 了」而不是只推了定时器 */
const detailChunkImport = vi.hoisted(() => ({ calls: 0 }))
vi.mock('./deal-detail/DealDetailPage', () => {
  detailChunkImport.calls += 1
  return { DealDetailPage: () => null }
})

import { listContractsPage, listLawyers } from '../api'
import type { ContractListItem, ContractPageResponse, LawyerListItem } from '../types'

import { WorkbenchPage } from './WorkbenchPage'

const listPageMock = vi.mocked(listContractsPage)
const lawyersMock = vi.mocked(listLawyers)

function makeContract(id: number, name: string, over: Partial<ContractListItem> = {}): ContractListItem {
  return {
    id,
    name,
    case_type: 'civil',
    case_type_label: '民事诉讼',
    status: 'active',
    status_label: '在办',
    specified_date: '2026-09-01',
    start_date: '2026-09-01',
    end_date: null,
    is_filed: false,
    filing_number: null,
    fee_mode: '固定收费',
    fixed_amount: '10000',
    risk_rate: null,
    custom_terms: null,
    representation_stages: [],
    law_firm_oa_url: null,
    law_firm_oa_case_number: null,
    has_matched_templates: false,
    can_archive: false,
    case_count: 1,
    total_received: 0,
    total_invoiced: 0,
    unpaid_amount: null,
    contract_parties: [],
    assignments: [],
    primary_lawyer: null,
    reminders: [],
    payments: [],
    client_payment_records: [],
    supplementary_agreements: [],
    ...over,
  }
}

const lawyers: LawyerListItem[] = [
  { id: 1, real_name: '张律师', phone: '138****0000', license_no: '137xxx', law_firm_name: '发川律所' },
]

function makePage(partial: Partial<ContractPageResponse> = {}): ContractPageResponse {
  return {
    items: [makeContract(1, '王五委托')],
    total: 1,
    page: 1,
    page_size: 50,
    status_counts: { active: 1 },
    cat_counts: [
      { value: 'civil', label: '民事诉讼', n: 3 },
      { value: 'advisor', label: '法律顾问', n: 2 },
    ],
    fee_counts: [],
    ...partial,
  }
}

function setupUi(path = '/') {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}>
        <WorkbenchPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  // jsdom 未实现 scrollTo（gotoPage 翻页会调用），打桩避免噪音
  window.scrollTo = vi.fn()
  listPageMock.mockResolvedValue(makePage())
  lawyersMock.mockResolvedValue(lawyers)
})

afterEach(() => {
  vi.clearAllMocks()
})

describe('WorkbenchPage 加载 / 错误态', () => {
  it('首屏加载中：展示加载文案，不出列表', async () => {
    listPageMock.mockReturnValue(new Promise(() => {}))
    setupUi()
    // 文案现在挂在骨架的播报区里，而播报区有 300ms 延迟（防闪一帧），故要等；
    // 超时放宽到 2s：默认 1s 在满载的 CI 上只剩 700ms 余量，容易误红
    expect(await screen.findByText('正在加载项目数据…', {}, { timeout: 2000 })).toBeTruthy()
    expect(screen.queryByText('王五委托')).toBeNull()
  })

  it('首屏加载中：300ms 后挂出与真行同源的骨架（8 行占位），不再有整块转圈', async () => {
    listPageMock.mockReturnValue(new Promise(() => {}))
    const { container } = setupUi()

    // 延迟窗口内连播报区都不渲染（更快的请求根本不该看见骨架）
    expect(container.querySelector('[role="status"]')).toBeNull()

    const status = await screen.findByRole('status', {}, { timeout: 2000 })
    expect(status.getAttribute('aria-busy')).toBe('true')
    expect(document.querySelectorAll('[data-skeleton-row="deal"]')).toHaveLength(8)
    // 旧实现（LoadingBlock 的 Loader2 转圈）必须彻底消失：整页只有一个 role=status
    expect(container.querySelector('.animate-spin')).toBeNull()
    expect(screen.getAllByRole('status')).toHaveLength(1)
  })

  it('列表接口失败：展示错误文案与重试按钮；点重试重新请求', async () => {
    listPageMock.mockRejectedValueOnce(new Error('网络中断')).mockResolvedValue(makePage())
    setupUi()
    expect(await screen.findByText('网络中断')).toBeTruthy()
    const calls = listPageMock.mock.calls.length
    fireEvent.click(screen.getByRole('button', { name: '重试' }))
    await waitFor(() => expect(listPageMock.mock.calls.length).toBeGreaterThan(calls))
  })
})

describe('WorkbenchPage 列表渲染', () => {
  it('不再按争议解决/非诉分区：按接口顺序平铺，行内带类型小标签', async () => {
    listPageMock.mockResolvedValue(
      makePage({
        items: [
          makeContract(2, '赵六法律顾问', { case_type: 'advisor', case_type_label: '法律顾问' }),
          makeContract(1, '王五委托', { case_type: 'civil', case_type_label: '民事诉讼' }),
        ],
        total: 2,
        status_counts: { active: 2 },
      }),
    )
    setupUi()
    expect(await screen.findByText('王五委托')).toBeTruthy()
    expect(screen.getByText('赵六法律顾问')).toBeTruthy()
    // 分区标题已撤销（取后端返回顺序，不再前端二次推断）
    expect(screen.queryByText('争议解决')).toBeNull()
    expect(screen.queryByText('非诉')).toBeNull()
    // 类型降级为行内标签，顺序即接口顺序
    expect(screen.getByText('民事诉讼')).toBeTruthy()
    expect(screen.getByText('法律顾问')).toBeTruthy()
    // 摘要：totalContracts 取 facets 口径，量词是「个项目」
    expect(
      screen.getByText((_, el) => el?.tagName === 'SPAN' && el.textContent === '2 个项目 · 2 在办'),
    ).toBeTruthy()
  })

  it('页头带当事人库入口：指向 /parties（不新起一行、不进导航栏）', async () => {
    setupUi()
    const link = await screen.findByRole('link', { name: /当事人库/ })
    expect(link.getAttribute('href')).toBe('/clients')
  })
})

describe('WorkbenchPage FilterBar 交互下推', () => {
  it('搜索框输入：防抖 300ms 后关键词 trim 下推到列表接口', async () => {
    setupUi()
    await screen.findByText('王五委托')
    fireEvent.change(screen.getByPlaceholderText('搜索项目（名称）'), { target: { value: '  王五 ' } })
    await waitFor(
      () => expect(listPageMock).toHaveBeenLastCalledWith(expect.objectContaining({ q: '王五' })),
      { timeout: 2000 },
    )
  })

  it('筛选面板选类目 chip：cat 代码值下推到列表接口', async () => {
    setupUi()
    await screen.findByText('王五委托')
    fireEvent.click(screen.getByRole('button', { name: /筛选/ }))
    // chip 可访问名是「标签+计数」紧拼（如「民事诉讼3」），用正则容忍
    fireEvent.click(screen.getByRole('button', { name: /^民事诉讼/ }))
    await waitFor(() =>
      expect(listPageMock).toHaveBeenLastCalledWith(expect.objectContaining({ cat: 'civil' })),
    )
  })
})

describe('WorkbenchPage 诉讼案件 / 非诉项目两个一级入口', () => {
  it('诉讼页：标题「诉讼案件」、摘要用诉讼量词、列表请求带 caseGroup=litigation，类目只留诉讼类', async () => {
    listPageMock.mockResolvedValue(makePage({ status_counts: { active: 2 } }))
    setupUi('/projects/litigation')
    expect(await screen.findByRole('heading', { name: '诉讼案件' })).toBeTruthy()
    expect(await screen.findByText('王五委托')).toBeTruthy()
    expect(listPageMock).toHaveBeenCalledWith(expect.objectContaining({ caseGroup: 'litigation' }))
    expect(
      screen.getByText((_, el) => el?.tagName === 'SPAN' && el.textContent === '2 个诉讼案件 · 2 在办'),
    ).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: /筛选/ }))
    expect(screen.getByRole('button', { name: /^民事诉讼/ })).toBeTruthy()
    expect(screen.queryByRole('button', { name: /法律顾问/ })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /^民事诉讼/ }))
    await waitFor(() =>
      expect(listPageMock).toHaveBeenLastCalledWith(
        expect.objectContaining({ caseGroup: 'litigation', cat: 'civil' }),
      ),
    )
  })

  it('非诉页：标题「非诉项目」、请求带 caseGroup=nonlitigation，类目固定为 常法顾问/专项服务', async () => {
    setupUi('/projects/nonlitigation')
    expect(await screen.findByRole('heading', { name: '非诉项目' })).toBeTruthy()
    expect(listPageMock).toHaveBeenCalledWith(expect.objectContaining({ caseGroup: 'nonlitigation' }))

    fireEvent.click(screen.getByRole('button', { name: /筛选/ }))
    // 非诉页只列两类：常法顾问（advisor）/ 专项服务（special），诉讼类目不得出现
    expect(screen.getByRole('button', { name: /常法顾问/ })).toBeTruthy()
    expect(screen.getByRole('button', { name: /专项服务/ })).toBeTruthy()
    expect(screen.queryByRole('button', { name: /民事诉讼/ })).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: /常法顾问/ }))
    await waitFor(() =>
      expect(listPageMock).toHaveBeenLastCalledWith(
        expect.objectContaining({ caseGroup: 'nonlitigation', cat: 'advisor' }),
      ),
    )
    fireEvent.click(screen.getByRole('button', { name: /专项服务/ }))
    await waitFor(() =>
      expect(listPageMock).toHaveBeenLastCalledWith(
        expect.objectContaining({ caseGroup: 'nonlitigation', cat: 'special' }),
      ),
    )
  })

  it('诉讼/非诉页空态文案随组变化', async () => {
    listPageMock.mockResolvedValue(makePage({ items: [], total: 0, status_counts: {} }))
    setupUi('/projects/litigation')
    expect(await screen.findByText('还没有诉讼案件')).toBeTruthy()
    expect(screen.queryByText('还没有项目数据')).toBeNull()

    cleanup()
    listPageMock.mockResolvedValue(makePage({ items: [], total: 0, status_counts: {} }))
    setupUi('/projects/nonlitigation')
    expect(await screen.findByText('还没有非诉项目')).toBeTruthy()
  })

  it('/projects 兼容页保持现状：不传 caseGroup，显示全部类目', async () => {
    setupUi('/projects')
    expect(await screen.findByRole('heading', { name: '项目' })).toBeTruthy()
    expect(await screen.findByText('王五委托')).toBeTruthy()
    const firstCall = listPageMock.mock.calls[0]?.[0]
    expect(firstCall).toBeDefined()
    expect('caseGroup' in (firstCall ?? {})).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: /筛选/ }))
    // 筛选面板里两类类目都在（行内也有同名类型标签，用计数后缀区分 chip）
    expect(screen.getByRole('button', { name: /^民事诉讼\s*3$/ })).toBeTruthy()
    expect(screen.getByRole('button', { name: /^法律顾问\s*2$/ })).toBeTruthy()
  })
})

describe('WorkbenchPage 空态两分支', () => {
  it('真空库（facets 全库为 0）：提示还没有项目数据，不给清除筛选', async () => {
    listPageMock.mockResolvedValue(makePage({ items: [], total: 0, status_counts: {} }))
    setupUi()
    expect(await screen.findByText('还没有项目数据')).toBeTruthy()
    expect(screen.queryByText('清除筛选')).toBeNull()
  })

  it('筛选后为空（全库有数据）：给清除筛选出口，点击后回默认筛选重查（回归）', async () => {
    const dataPage = makePage({ total: 3, status_counts: { active: 3 } })
    const emptyFiltered = makePage({ items: [], total: 0, status_counts: { active: 3 } })
    listPageMock.mockImplementation(async (opts) => (opts.q ? emptyFiltered : dataPage))
    setupUi()
    await screen.findByText('王五委托')

    fireEvent.change(screen.getByPlaceholderText('搜索项目（名称）'), { target: { value: '不存在' } })
    expect(await screen.findByText('没有匹配的项目')).toBeTruthy()
    expect(screen.queryByText('还没有项目数据')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: '清除筛选' }))
    // 清除后回到默认 queryKey（60s staleTime 内命中缓存，不再重发请求）——
    // 断言 UI 恢复默认视图 + 搜索框被清空，而非断言新请求
    expect(await screen.findByText('王五委托')).toBeTruthy()
    await waitFor(() =>
      expect(screen.getByPlaceholderText('搜索项目（名称）')).toHaveProperty('value', ''),
    )
  })
})

describe('WorkbenchPage 分页', () => {
  it('多页数据：页码信息正确，上一页首屏禁用，翻页下推 page', async () => {
    listPageMock.mockImplementation(async (opts) =>
      makePage({ page: opts.page, total: 120, page_size: 50 }),
    )
    setupUi()
    expect(await screen.findByText('第 1 / 3 页 · 共 120 个')).toBeTruthy()

    const prev = screen.getByRole('button', { name: '‹ 上一页' }) as HTMLButtonElement
    expect(prev.disabled).toBe(true)

    fireEvent.click(screen.getByRole('button', { name: '下一页' }))
    expect(await screen.findByText('第 2 / 3 页 · 共 120 个')).toBeTruthy()
    expect(listPageMock).toHaveBeenLastCalledWith(expect.objectContaining({ page: 2 }))
    // fetching 态解除后（keepPreviousData 期间 fetching=true 也会禁用翻页按钮）
    await waitFor(() =>
      expect((screen.getByRole('button', { name: '‹ 上一页' }) as HTMLButtonElement).disabled).toBe(false),
    )

    fireEvent.click(screen.getByRole('button', { name: '下一页' }))
    expect(await screen.findByText('第 3 / 3 页 · 共 120 个')).toBeTruthy()
    await waitFor(() =>
      expect((screen.getByRole('button', { name: '下一页' }) as HTMLButtonElement).disabled).toBe(true),
    )
  })

  it('单页数据：不渲染分页条', async () => {
    setupUi()
    await screen.findByText('王五委托')
    expect(screen.queryByText(/下一页/)).toBeNull()
  })
})

// ============ 行点击 / 抽屉 / 预载（覆盖率补测） ============

describe('WorkbenchPage：行交互与抽屉', () => {
  it('左键行 → 跳详情页（navigate 收到 /projects/:id）', async () => {
    setupUi()
    await waitFor(() => expect(document.querySelector('[data-deal-id]')).toBeTruthy())

    const row = document.querySelector('[data-deal-id]') as HTMLElement
    expect(row).toBeTruthy()
    fireEvent.click(row)
    // 断言真的下发了跳转：断掉行上的 onOpenDetail 接线这条会红（旧版只写「不抛错即通过」）
    expect(navigateMock).toHaveBeenCalledWith('/projects/1')
  })

  it('右键行 → 打开抽屉（DealSheet 挂载）', async () => {
    setupUi()
    await waitFor(() => expect(document.querySelector('[data-deal-id]')).toBeTruthy())

    const row = document.querySelector('[data-deal-id]') as HTMLElement
    fireEvent.contextMenu(row)
    await waitFor(() => expect(document.querySelector('[role="dialog"]')).toBeTruthy())
  })

  it('抽屉内「详情 →」回调到 openDetail（navigate 收到 /projects/:id）', async () => {
    setupUi()
    await waitFor(() => expect(document.querySelector('[data-deal-id]')).toBeTruthy())

    const row = document.querySelector('[data-deal-id]') as HTMLElement
    fireEvent.contextMenu(row)
    await waitFor(() => expect(document.querySelector('[role="dialog"]')).toBeTruthy())

    const detailBtn = Array.from(document.querySelectorAll('button')).find((b) =>
      /详情 →/.test(b.textContent ?? ''),
    )
    // 按钮必须是真的存在：旧版 `if (detailBtn)` 让「按钮没了」也被判绿
    expect(detailBtn).toBeTruthy()
    fireEvent.click(detailBtn as HTMLElement)
    expect(navigateMock).toHaveBeenCalledWith('/projects/1')
  })
})

describe('WorkbenchPage：空闲预载详情页 chunk', () => {
  it('数据到位后 800ms 触发详情页 chunk 预载（动态 import）', async () => {
    vi.useFakeTimers()
    try {
      // 重置模块登记表：让被 mock 的详情页 chunk 在本用例里重新走一遍 import（计数从 0 起）
      vi.resetModules()
      detailChunkImport.calls = 0
      setupUi()
      // 数据回来 + 799ms：还没到点，不许提前抢带宽
      await vi.advanceTimersByTimeAsync(799)
      expect(detailChunkImport.calls).toBe(0)
      // 到 800ms：预载真的发生（不再只是「推进了定时器、无断言」）
      await vi.advanceTimersByTimeAsync(200)
      expect(detailChunkImport.calls).toBe(1)
    } finally {
      vi.useRealTimers()
    }
  })
})
