// @vitest-environment jsdom
/**
 * NonLitDetailPage：非诉项目详情页（页面级编排）。
 *
 * 这一层最难也最该被钉住的是**非诉内部的三种工作脊椎**怎么分流，
 * 因为判错会让泰国租赁审查落到「设计阶段 / 校验交付物」卡上，律师看不到逐条审查：
 * - case_type=advisor          → 常法顾问工作台；左栏是**服务事项流**，事实卡里带文件夹
 * - case_type=special          → 专项工作台；左栏是**阶段与交付物表**，右栏顶端是
 *   真实的合同文件夹卡（可绑定 / 可浏览 / 可新建——见下面「文件夹卡」一节）
 * - case_type=special + 合同名含「合同审查」→ 跨境工作台（后端只有两个 code，
 *   跨境只能靠合同名区分）
 * - 其它未知 case_type         → 兜底跨境
 *
 * 另外覆盖三态（非法 id → 重定向 /projects、加载中、加载失败可重试）、
 * 周期轴标题（常法=服务期、专项=项目周期 + 阶段图例）与「下一程序」块。
 *
 * 编排层之外的一切（布局、右栏、各工作台）全部 stub：它们各有自己的测试。
 */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  params: { id: '318' } as { id: string | undefined },
  page: {} as Record<string, unknown>,
  special: {
    tree: [] as unknown[],
    saving: false,
    isLoading: false,
    stagesError: null,
    stageRoot: '3-办案' as string | null,
    rootCandidates: [] as unknown[],
    setStageRoot: vi.fn(),
    setTreeLocal: vi.fn(),
    saveStages: vi.fn(),
  },
  svc: {
    items: [] as unknown[],
    workItems: [] as unknown[],
    sourceSubpath: '3-办案',
    mailSource: null as string | null,
    candidates: [] as unknown[],
    isLoading: false,
  },
  cl: {
    items: [] as unknown[],
    logs: [] as unknown[],
    isLoading: false,
    saving: false,
    add: vi.fn(),
    update: vi.fn(),
    remove: vi.fn(),
  },
  netWidth: 1440,
  toast: { success: vi.fn(), info: vi.fn(), error: vi.fn() },
  termBar: vi.fn(),
  layout: vi.fn(),
  rail: vi.fn(),
  folders: vi.fn(),
  svcStream: vi.fn(),
  phaseList: vi.fn(),
  advisorWb: vi.fn(),
  crossBorderWb: vi.fn(),
  header: vi.fn(),
  listFolderEntries: vi.fn(),
}))

vi.mock('react-router', async (importOriginal) => {
  const actual = await importOriginal<typeof import('react-router')>()
  return { ...actual, useParams: () => h.params }
})

vi.mock('sonner', () => ({ toast: h.toast }))

vi.mock('./use-deal-detail-page', () => ({
  useDealDetailPage: () => h.page,
  soonToast: (what: string) => h.toast.info(what + '正在开发中'),
  useDealCopilotContext: vi.fn(),
}))
vi.mock('./use-service-items', () => ({ useServiceItems: () => h.svc }))
vi.mock('./use-contract-logs', () => ({ useContractLogs: () => h.cl }))
vi.mock('./use-special-phases', () => ({ useSpecialPhases: () => h.special }))
vi.mock('./use-net-width', () => ({
  useNetWidth: () => h.netWidth,
}))
vi.mock('./refetch-contract', () => ({ refetchContractAndCases: vi.fn() }))
vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  listFolderEntries: h.listFolderEntries,
  // 新增期限弹窗挂载即拉类型；这里给一份最小清单，断言只看开合与归属
  listReminderTypes: vi.fn(async () => [{ value: 'other', label: '其他' }]),
  createReminder: vi.fn(),
}))
// 本文件测的是接线，不挂真实 QueryClient：新增期限弹窗会跑
// useQuery('/reminders/types')，给一个「永远在途」的桩即可（它不参与断言）
vi.mock('@tanstack/react-query', () => ({
  useQuery: () => ({ data: undefined, isPending: true, isError: false, refetch: vi.fn() }),
  useQueryClient: () => ({ invalidateQueries: vi.fn(), refetchQueries: vi.fn() }),
}))

/* ---- 展示层全部 stub：本文件测接线，不测呈现 ---- */
vi.mock('./DetailHeader', () => ({
  DetailHeader: (props: { deal: { client: string }; extraActions?: React.ReactNode }) => {
    h.header(props)
    return (
      <div>
        HEADER:{props.deal.client}
        <div>HEADER_EXTRA:{(props.extraActions as React.ReactNode) ?? null}</div>
      </div>
    )
  },
}))
vi.mock('./ClientUploadAction', () => ({
  ClientUploadAction: ({ deal }: { deal: { id: number } }) => <div>CLIENT_UPLOAD_ACTION:{deal.id}</div>,
}))
vi.mock('./TermBar', () => ({
  TermBar: (props: Record<string, unknown>) => {
    h.termBar(props)
    return <div>TERMBAR:{typeof props.title === 'string' ? props.title : '服务期'}</div>
  },
}))
vi.mock('./DealDocLayout', () => ({
  DOC_SIDE_BY_SIDE_MIN: 1100,
  // 页面宽度壳与真实导出同源（被测页面只把它挂在 <main className> 上）
  DETAIL_PAGE_CLS: 'app-page-enter @container mx-auto max-w-[1280px]',
  DealDocLayout: (props: {
    picked: unknown
    docSideBySide: boolean
    immersive: boolean
    aside: unknown
    rail: unknown
    children: React.ReactNode
  }) => {
    h.layout(props)
    return (
      <div>
        LAYOUT:picked={String(props.picked !== null)}/side={String(props.docSideBySide)}/immersive={String(props.immersive)}
        <div>ASIDE:{JSON.stringify(Boolean(props.aside))}</div>
        <div>RAIL:{JSON.stringify(Boolean(props.rail))}</div>
        {props.aside as React.ReactNode}
        {props.rail as React.ReactNode}
        <div>{props.children}</div>
      </div>
    )
  },
}))
vi.mock('./DetailRail', () => ({
  DetailRail: (props: Record<string, unknown>) => {
    h.rail(props)
    return <div>DETAIL_RAIL</div>
  },
}))
vi.mock('./ContractFolderSection', () => ({
  ContractFolderSection: (props: {
    contractId: number
    standalone?: boolean
    onOpenFile?: (f: { subpath: string; name: string }) => void
  }) => {
    h.folders(props)
    return (
      <button type="button" onClick={() => props.onOpenFile?.({ subpath: '1-律师资料/律师函.docx', name: '律师函.docx' })}>
        FOLDER_SECTION:{props.contractId}
      </button>
    )
  },
}))
vi.mock('./ServiceItemStream', () => ({
  ServiceItemStream: (props: Record<string, unknown>) => {
    h.svcStream(props)
    return <div>SERVICE_STREAM</div>
  },
}))
vi.mock('./PhaseListCard', () => ({
  PhaseListCard: (props: Record<string, unknown>) => {
    h.phaseList(props)
    return <div>PHASE_LIST</div>
  },
}))
vi.mock('./nonlit-workbench', () => ({
  AdvisorWorkbench: (props: Record<string, unknown>) => {
    h.advisorWb(props)
    return <div>ADVISOR_WB</div>
  },
  CrossBorderWorkbench: (props: Record<string, unknown>) => {
    h.crossBorderWb(props)
    return <div>CROSSBORDER_WB</div>
  },
}))
vi.mock('./ContractFileOverlays', () => ({ ContractFileOverlays: () => <div>OVERLAYS</div> }))
vi.mock('./PaymentDialog', () => ({ PaymentDialog: () => <div>PAY_DIALOG</div> }))

import { MemoryRouter } from 'react-router'

import { NonLitDetailPage } from './NonLitDetailPage'

/** 页面里有 <Navigate>/<Link>，必须在 Router 上下文里渲染 */
function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/projects/318']}>
      <NonLitDetailPage />
    </MemoryRouter>,
  )
}

/** 最小可用 deal：只有本页读到的字段 */
function deal(over: Record<string, unknown> = {}) {
  return {
    id: 318,
    client: '某某银行股份有限公司',
    caseType: 'advisor',
    team: [],
    from: '2026-01-01',
    to: '2026-12-31',
    parties: { client: '某某银行' },
    amountNum: 1000,
    totalReceived: '¥0',
    ...over,
  }
}

function basePage(over: Record<string, unknown> = {}) {
  return {
    valid: true,
    d: { isLoading: false, error: null, refetch: vi.fn(), today: new Date('2026-06-30') },
    deal: deal(),
    deadlines: [],
    contacts: [],
    money: [],
    next: null,
    ...over,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  h.params = { id: '318' }
  h.page = basePage()
  h.special = {
    tree: [],
    saving: false,
    isLoading: false,
    stagesError: null,
    stageRoot: '3-办案',
    rootCandidates: [],
    setStageRoot: vi.fn(),
    setTreeLocal: vi.fn(),
    saveStages: vi.fn(),
  }
  h.svc = { items: [], workItems: [], sourceSubpath: '3-办案', mailSource: null, candidates: [], isLoading: false }
  h.cl = { items: [], logs: [], isLoading: false, saving: false, add: vi.fn(), update: vi.fn(), remove: vi.fn() }
  h.netWidth = 1440
})

describe('NonLitDetailPage · 三态', () => {
  it('非法 id → 跳 /projects（不渲染页面骨架）', () => {
    h.page = basePage({ valid: false, deal: null })
    const { container } = renderPage()
    expect(container.textContent).toBe('')
    expect(screen.queryByText('CHILDREN:yes')).toBeNull()
  })

  it('加载中：显示「正在加载项目…」', () => {
    h.page = basePage({ deal: null, d: { isLoading: true, error: null, refetch: vi.fn(), today: new Date() } })
    renderPage()
    expect(screen.getByText('正在加载项目…')).toBeTruthy()
  })

  it('失败：显示后端错误并可重试', () => {
    const refetch = vi.fn()
    h.page = basePage({ deal: null, d: { isLoading: false, error: '合同不存在', refetch, today: new Date() } })
    renderPage()
    expect(screen.getByText('合同不存在')).toBeTruthy()
    fireEvent.click(screen.getByText('重试'))
    expect(refetch).toHaveBeenCalled()
  })

  it('deal 缺失但没报错：兜底文案「项目不存在」', () => {
    h.page = basePage({ deal: null })
    renderPage()
    expect(screen.getByText('项目不存在')).toBeTruthy()
  })
})

describe('NonLitDetailPage · 工作台分流', () => {
  it('advisor → 顾问工作台 + 服务事项流 + 右栏带文件夹', () => {
    renderPage()
    expect(screen.getByText('ADVISOR_WB')).toBeTruthy()
    expect(screen.getByText('SERVICE_STREAM')).toBeTruthy()
    expect(screen.queryByText('PHASE_LIST')).toBeNull()
    expect(h.rail.mock.calls[0]![0]).toMatchObject({ showFolder: true })
  })

  it('客户上传只出现在页头动作区（一行按钮），不在左栏另占一张大卡', () => {
    renderPage()
    expect(screen.getByText('CLIENT_UPLOAD_ACTION:318')).toBeTruthy()
    // 它挂在页头的 extraActions 上（页头 stub 把它渲染在 HEADER_EXTRA 之下）
    const headerProps = h.header.mock.calls[0]![0] as { extraActions?: unknown }
    expect(headerProps.extraActions).toBeTruthy()
    // 左栏工作台栈里不再有这张卡
    expect(screen.queryByText('生成客户上传链接')).toBeNull()
  })

  it('顾问工作台的入参全是真实来源：合同 + 扫描到的事项 + 今天（不再自带演示数据）', () => {
    h.svc = { ...h.svc, items: [{ date: '2026-11-12', kind: '咨询', title: '起草律师函', status: 'done' }] }
    renderPage()
    const props = h.advisorWb.mock.calls[0]![0] as Record<string, unknown>
    expect(props.deal).toBeTruthy()
    expect(props.items).toEqual(h.svc.items)
    expect(typeof props.today).toBe('string')
    // 演示时代这里没有任何入参（组件自己读 DEMO_*），有了入参才谈得上真数据
    expect(Object.keys(props).sort()).toEqual(['deal', 'items', 'today'])
  })

  it('special → 只有阶段与交付物表（读数在其卡头，不再另挂汇总卡）+ 右栏顶端是真实文件夹卡', () => {
    h.page = basePage({ deal: deal({ caseType: 'special' }) })
    h.special = { ...h.special, tree: [{ key: 'a', name: '尽职调查', acceptance: '', open: false, startDate: '', folders: [], deliverables: [] }] }
    renderPage()
    // 专项线不套演示工作台：主交互就是下面那张真表，读数已经长在它的卡头上
    expect(screen.getByText('PHASE_LIST')).toBeTruthy()
    expect(screen.queryByText('SERVICE_STREAM')).toBeNull()
    expect(h.advisorWb).not.toHaveBeenCalled()
    expect(h.crossBorderWb).not.toHaveBeenCalled()
    expect(h.phaseList.mock.calls[0]![0]).toMatchObject({ tree: h.special.tree })
    // 文件夹卡挂在 aside（右栏顶端）且独占一张卡；事实卡里的那一节关掉，不重复两份
    expect(h.folders.mock.calls[0]![0]).toMatchObject({ contractId: 318, standalone: true })
    expect(h.rail.mock.calls[0]![0]).toMatchObject({ showFolder: false })
  })

  it('advisor → 不渲染独立的文件夹卡（文件夹在事实卡里，见 DetailRail）', () => {
    renderPage()
    expect(screen.queryByText(/FOLDER_SECTION/)).toBeNull()
  })

  it('special + 合同名含「合同审查」→ 跨境工作台（后端 case_type 分不出跨境）', () => {
    h.page = basePage({ deal: deal({ caseType: 'special', client: '泰国工厂租赁合同审查' }) })
    renderPage()
    expect(screen.getByText('CROSSBORDER_WB')).toBeTruthy()
    // 跨境页仍属专项：阶段表照常渲染
    expect(screen.getByText('PHASE_LIST')).toBeTruthy()
  })

  it('未知 case_type → 兜底跨境工作台', () => {
    h.page = basePage({ deal: deal({ caseType: 'mystery' }) })
    renderPage()
    expect(screen.getByText('CROSSBORDER_WB')).toBeTruthy()
    expect(screen.getByText('SERVICE_STREAM')).toBeTruthy()
  })
})

describe('NonLitDetailPage · 周期轴', () => {
  it('常法：服务期轴 + 事项刻度（events 来自服务事项流）', () => {
    h.svc = {
      ...h.svc,
      items: [{ date: '2026-03-01', kind: '合同', title: '租赁合同审查', status: 'done' }],
      workItems: [{ date: '2026-03-01', kind: '合同', title: '租赁合同审查', status: 'done' }],
    }
    renderPage()
    const props = h.termBar.mock.calls[0]![0]
    expect(props.title).toBeUndefined()
    expect(props.events).toEqual([{ date: '2026-03-01', title: '租赁合同审查' }])
  })

  it('专项：项目周期轴 + 阶段里程碑与「阶段 N / M」图例', () => {
    h.page = basePage({ deal: deal({ caseType: 'special' }) })
    h.special = {
      ...h.special,
      tree: [
        { key: 'a', name: '尽职调查', state: 'done', startDate: '2026-02-01', folders: [], deliverables: [] },
        { key: 'b', name: '税务清算', state: 'doing', startDate: '', folders: [], deliverables: [] },
      ],
    }
    renderPage()
    const props = h.termBar.mock.calls[0]![0]
    expect(props.title).toBe('项目周期')
    // 只有带 startDate 的阶段成为里程碑，状态映射 done→ok / doing→doing
    expect(props.milestones).toEqual([{ date: '2026-02-01', title: '尽职调查', state: 'ok' }])
    expect(props.legend).toBe('阶段 1 / 2')
  })

  it('没有阶段时不给图例（不写 0 / 0）', () => {
    h.page = basePage({ deal: deal({ caseType: 'special' }) })
    renderPage()
    expect(h.termBar.mock.calls[0]![0].legend).toBeUndefined()
  })

  it('缺 from/to 时整条轴不渲染', () => {
    h.page = basePage({ deal: deal({ from: null, to: null }) })
    renderPage()
    expect(h.termBar).not.toHaveBeenCalled()
  })
})

describe('NonLitDetailPage · 右栏与下一程序', () => {
  it('右栏拿到完整事实卡入参（期限/当事人/团队/收费/动作）', () => {
    const dealObj = deal()
    h.page = basePage({ deal: dealObj, deadlines: [{ id: 1 }], contacts: [{ group: '当事人', rows: [] }], money: [['标的额', '¥1,000']] })
    renderPage()
    const props = h.rail.mock.calls[0]![0]
    expect(props.deal).toBe(dealObj)
    expect(props.team).toEqual([])
    expect(props.deadlines).toEqual([{ id: 1 }])
    expect(props.moneyRows).toEqual([['标的额', '¥1,000']])
    // 动作都是函数：新增期限 / 新增收款 / 开文件 / 发起审查（发票池入口已删，见 RailFees）
    for (const fn of ['onAddDue', 'onAddPayment', 'onOpenFile', 'onReviewFile']) {
      expect(typeof props[fn]).toBe('function')
    }
  })

  it('「＋ 新增期限」打开新增期限弹窗（不再是一句 toast）', async () => {
    renderPage()
    act(() => h.rail.mock.calls[0]![0].onAddDue())
    expect(await screen.findByText('新增期限')).toBeTruthy()
    // 非诉没有案件卡：归属只给「整个委托」
    expect(screen.getByRole('option', { name: '整个委托（合同层面）' })).toBeTruthy()
  })

  it('有 next 时渲染「下一程序」块，点「新建执行」打开建案弹窗', async () => {
    h.page = basePage({ next: '执行' })
    renderPage()
    expect(screen.getByText('下一程序')).toBeTruthy()
    fireEvent.click(screen.getByText('新建执行'))
    expect(await screen.findByRole('dialog')).toBeTruthy()
    expect(screen.getByText('新建执行案件')).toBeTruthy()
  })

  it('没有 next 时不渲染「下一程序」', () => {
    renderPage()
    expect(screen.queryByText('下一程序')).toBeNull()
  })

  it('常法「＋记事项」打开记事项弹窗（写一条日志，不建办案目录）', async () => {
    h.page = basePage({ deal: deal({ caseType: 'advisor' }) })
    renderPage()
    act(() => h.svcStream.mock.calls[0]![0].onAdd())
    expect(await screen.findByText('记事项')).toBeTruthy()
    // 文案要说清落点：往来进「邮件往来」，产物才放办案
    expect(screen.getByText(/放进合同根下的「邮件往来」/)).toBeTruthy()
  })

  it('手记可改可删：点铅笔打开「改事项」，点垃圾桶调删除', async () => {
    h.page = basePage({ deal: deal({ caseType: 'advisor' }) })
    h.cl = {
      ...h.cl,
      logs: [
        {
          id: 7,
          event_date: '2026-05-01',
          title: '电话答复租金调整',
          content: '',
          source_subfolder: '',
          actor_name: '',
          created_at: '2026-05-01T10:00:00',
        },
      ],
    }
    renderPage()
    fireEvent.click(screen.getByLabelText('改：电话答复租金调整'))
    expect(await screen.findByText('改事项')).toBeTruthy()
    fireEvent.click(screen.getByLabelText('删：电话答复租金调整'))
    expect(h.cl.remove).toHaveBeenCalledWith(7)
  })
})

describe('NonLitDetailPage · 文件夹卡与文件预览', () => {
  it('文件夹卡点文件 → 进预览态，并把布局切到「文档在右」', async () => {
    h.page = basePage({ deal: deal({ caseType: 'special' }) })
    renderPage()
    expect(h.layout.mock.calls[0]![0]).toMatchObject({ picked: null, docSideBySide: false })

    fireEvent.click(screen.getByText('FOLDER_SECTION:318'))
    expect(await screen.findByText(/LAYOUT:picked=true\/side=true\/immersive=false/)).toBeTruthy()
    expect(h.layout.mock.calls.at(-1)![0].picked).toEqual({
      subpath: '1-律师资料/律师函.docx',
      name: '律师函.docx',
    })
  })

  it('当前预览的文件回传给文件夹卡（树里那一行高亮）', async () => {
    h.page = basePage({ deal: deal({ caseType: 'special' }) })
    renderPage()
    fireEvent.click(screen.getByText('FOLDER_SECTION:318'))
    await waitFor(() =>
      expect(h.folders.mock.calls.at(-1)![0]).toMatchObject({ selectedSubpath: '1-律师资料/律师函.docx' }),
    )
  })
})
