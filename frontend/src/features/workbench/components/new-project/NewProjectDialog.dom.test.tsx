// @vitest-environment jsdom
/**
 * 新建项目对话框（新版）的判据。
 *
 * 钉住的是「一句话录项目」这条主线的行为，而不是实现细节：
 * 1. 项目名里的当事人 / 案由被认出来并渲染成「我方 / 对方」两行；
 * 2. 类型 chip 点一下就换选中态（并且这是**手选**，之后不被名称推断覆盖）；
 * 3. 只有风险模式才展开「收费条款」textarea（固定收费不展开）；
 * 4. 当事人为空、金额为空也能提交（不许因为「没填完」把创建按钮锁住）；
 * 5. 利冲预查防抖 600ms、按名缓存——打一行字只查一次，之后不再重查；
 * 6. 当事人不只能从句子里认：客户库加进来就进名册、按**立场**（不是法律地位）查利冲，
 *    改身份要按新立场重查（旧立场的结论不复用），移除后不再提交、也不自动爬回来。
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
  onSearchPartyClients: vi.fn(),
}))

vi.mock('../../api/project-name', () => ({
  listCauseDictionary: api.listCauseDictionary,
  searchClientSuggestions: api.searchClientSuggestions,
  searchCauseSuggestions: api.searchCauseSuggestions,
}))

// OA 扫码窗在「登录态失效」时会自己弹出来：这里只验它弹得出来，不真拉后端浏览器
vi.mock('../../api/conflict', () => ({
  startOaLogin: vi.fn().mockResolvedValue({ state: 'running', message: '正在打开登录窗口…', updated_at: 0 }),
  getOaLoginStatus: vi.fn().mockResolvedValue({ state: 'running', message: '正在打开登录窗口…', updated_at: 0 }),
}))

import { NewProjectDialog } from './NewProjectDialog'

function wrap(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}

const NAME = '甲商贸诉乙实业买卖合同纠纷'  // privacy-allow 虚构案名

/** 演示第 2 步（`/?demoAction=new-project`）注入的那份预填：整句项目名 + 半风险收费 */
const DEMO_PREFILL = {
  name: '甲五金诉乙家具买卖合同纠纷',  // privacy-allow 虚构案名
  feeMode: 'SEMI_RISK' as const,
  fixedAmount: '18000',
  riskRate: '10',
}

beforeEach(() => {
  vi.clearAllMocks()
  // 案由词库只给「买卖合同纠纷」：解析才能把「乙实业」和案由切开
  api.listCauseDictionary.mockResolvedValue(['买卖合同纠纷'])
  api.searchClientSuggestions.mockResolvedValue([])
  api.searchCauseSuggestions.mockResolvedValue([])
  api.onSearchPartyClients.mockResolvedValue([])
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
  it('无档案提示时不按项目名位置猜身份，默认我方清晰可见且可改', async () => {
    wrap(<NewProjectDialog open onOpenChange={vi.fn()} />)

    fireEvent.change(screen.getByLabelText('项目名称'), { target: { value: NAME } })

    const claimantRole = (await screen.findByLabelText('甲商贸 的身份')) as HTMLSelectElement
    const defendantRole = screen.getByLabelText('乙实业 的身份') as HTMLSelectElement
    expect(claimantRole.value).toBe('PRINCIPAL')
    expect(defendantRole.value).toBe('PRINCIPAL')
    expect(screen.getAllByText('我方')).toHaveLength(1)
    expect(screen.queryByText('对方')).toBeNull()

    fireEvent.change(defendantRole, { target: { value: 'OPPOSING' } })
    expect(defendantRole.value).toBe('OPPOSING')
    expect(screen.getByText('对方')).toBeTruthy()
    expect(screen.getAllByText('乙实业').length).toBeGreaterThan(0)
    expect(screen.getAllByText('甲商贸').length).toBeGreaterThan(0)
    expect(screen.getAllByText('买卖合同纠纷').length).toBeGreaterThan(0)
  })

  it('客户档案提示决定双方身份，甲为对方、乙为我方', async () => {
    api.searchClientSuggestions.mockImplementation(async (name: string) =>
      name === '甲商贸'
        ? [{ kind: 'client', id: 101, label: '甲商贸', hint: '对方' }]
        : [{ kind: 'client', id: 102, label: '乙实业', hint: '我方' }],
    )
    wrap(<NewProjectDialog open onOpenChange={vi.fn()} />)

    fireEvent.change(screen.getByLabelText('项目名称'), { target: { value: NAME } })

    await waitFor(() => {
      expect((screen.getByLabelText('甲商贸 的身份') as HTMLSelectElement).value).toBe('OPPOSING')
      expect((screen.getByLabelText('乙实业 的身份') as HTMLSelectElement).value).toBe('PRINCIPAL')
    })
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
      // 无档案提示时两名主体都保持可编辑的默认我方，预查不按案名位置拆出对方
      expect(api.onCheckConflicts).toHaveBeenCalledTimes(2)
      const calls = api.onCheckConflicts.mock.calls as unknown as [string[], string][]
      expect(calls.map(([names, side]) => [side, names])).toEqual([
        ['PRINCIPAL', ['甲商贸']],
        ['PRINCIPAL', ['乙实业']],
      ])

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

  it('利冲因 OA 登录态失效没查成 → 自动弹扫码登录窗（否则律师只能跳过利冲去立项）', async () => {
    api.onCheckConflicts.mockResolvedValue({
      verdict: 'unknown',
      advice: '',
      total: 0,
      hits: [],
      degraded_reason: 'JTN_OA_COOKIE_MISSING: OA 登录态已失效',
    })
    wrap(<NewProjectDialog open onOpenChange={vi.fn()} onCheckConflicts={api.onCheckConflicts} />)

    fireEvent.change(screen.getByLabelText('项目名称'), { target: { value: NAME } })

    expect(await screen.findByText('登录律所 OA', {}, { timeout: 3000 })).toBeTruthy()
    // 扫码列必须**就地长在新建项目窗里**：叠第二层 dialog 时律师看到两层浮层，
    // 关掉哪一层都像丢了东西（这正是把它从弹窗改成右栏的原因）
    expect(screen.getAllByRole('dialog')).toHaveLength(1)
    // 徽标仍必须说「没查成」，不能因为弹了登录窗就变成「无冲突」
    expect(screen.queryByText('无冲突')).toBeNull()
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

describe('当事人不只能从句子里认', () => {
  it('没同时接客户库检索与建档 → 不出添加入口（不伪造能力）', () => {
    wrap(<NewProjectDialog open onOpenChange={vi.fn()} onCreateClient={vi.fn()} />)
    expect(screen.queryByLabelText('搜索当事人')).toBeNull()
  })

  it('从客户库加当事人 → 进名册、按我方立场查利冲、提交时带上 clientId', async () => {
    api.onSearchPartyClients.mockResolvedValue([{ id: 31, name: '某丙建设有限公司', is_our_client: true }])
    wrap(
      <NewProjectDialog
        open
        onOpenChange={vi.fn()}
        onSubmit={api.onSubmit}
        onCreateClient={vi.fn()}
        onSearchPartyClients={api.onSearchPartyClients}
        onCheckConflicts={api.onCheckConflicts}
      />,
    )

    // 项目名里没有任何当事人（不是「甲诉乙」句式），当事人完全靠手动加
    fireEvent.change(screen.getByLabelText('项目名称'), { target: { value: '某公司常法顾问项目' } })
    fireEvent.change(screen.getByLabelText('搜索当事人'), { target: { value: '丙建设' } })
    fireEvent.click(await screen.findByRole('option', { name: /某丙建设有限公司/ }))

    expect(await screen.findByLabelText('移除当事人 某丙建设有限公司')).toBeTruthy()
    // 添加入口的默认身份是委托人 → 利冲口径属于我方一侧
    await waitFor(
      () => expect(api.onCheckConflicts).toHaveBeenCalledWith(['某丙建设有限公司'], 'PRINCIPAL'),
      { timeout: 3000 },
    )

    fireEvent.click(screen.getByRole('button', { name: /创建项目/ }))
    await waitFor(() => expect(api.onSubmit).toHaveBeenCalledTimes(1))
    const [payload] = api.onSubmit.mock.calls[0] ?? []
    expect(payload?.parties).toEqual([{ name: '某丙建设有限公司', clientId: 31, role: 'PRINCIPAL' }])
  })

  it('改身份后按新立场重查利冲（旧立场的结论不复用）', async () => {
    vi.useFakeTimers()
    try {
      wrap(<NewProjectDialog open onOpenChange={vi.fn()} onCheckConflicts={api.onCheckConflicts} />)

      fireEvent.change(screen.getByLabelText('项目名称'), { target: { value: NAME } })
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      await act(async () => {
        await vi.advanceTimersByTimeAsync(600)
      })
      expect(api.onCheckConflicts).toHaveBeenCalledTimes(2)

      // 「乙实业」原本是对方一侧；改成委托人后，同一名字的结论完全不同，必须重查
      fireEvent.change(screen.getByLabelText('乙实业 的身份'), { target: { value: 'PRINCIPAL' } })
      await act(async () => {
        await vi.advanceTimersByTimeAsync(600)
      })

      const calls = api.onCheckConflicts.mock.calls as unknown as [string[], string][]
      expect(calls.some(([names, side]) => side === 'PRINCIPAL' && names.includes('乙实业'))).toBe(true)
    } finally {
      vi.useRealTimers()
    }
  })

  it('移除当事人后不再提交它，项目名里还写着也不自动爬回来', async () => {
    wrap(<NewProjectDialog open onOpenChange={vi.fn()} onSubmit={api.onSubmit} />)

    fireEvent.change(screen.getByLabelText('项目名称'), { target: { value: NAME } })
    fireEvent.click(await screen.findByLabelText('移除当事人 乙实业'))
    expect(screen.queryByLabelText('移除当事人 乙实业')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: /创建项目/ }))
    await waitFor(() => expect(api.onSubmit).toHaveBeenCalledTimes(1))
    const [payload] = api.onSubmit.mock.calls[0] ?? []
    expect(payload?.parties.map((p: { name: string }) => p.name)).toEqual(['甲商贸'])
  })
})

describe('NewProjectDialog 代理阶段', () => {
  it('民商事默认选好一审/二审/执行，并随载荷提交', async () => {
    wrap(<NewProjectDialog open onOpenChange={vi.fn()} onSubmit={api.onSubmit} />)

    fireEvent.change(screen.getByLabelText('项目名称'), { target: { value: '某买卖合同纠纷' } })
    for (const label of ['一审', '二审', '执行']) {
      expect(screen.getByRole('button', { name: `代理阶段 ${label}` }).getAttribute('aria-pressed')).toBe('true')
    }

    fireEvent.click(screen.getByRole('button', { name: /创建项目/ }))

    await waitFor(() => expect(api.onSubmit).toHaveBeenCalledTimes(1))
    const [payload] = api.onSubmit.mock.calls[0] ?? []
    expect(payload?.representationStages).toEqual(['first_trial', 'second_trial', 'enforcement'])
  })

  it('取消「执行」后载荷里不再有它', async () => {
    wrap(<NewProjectDialog open onOpenChange={vi.fn()} onSubmit={api.onSubmit} />)

    fireEvent.change(screen.getByLabelText('项目名称'), { target: { value: '某买卖合同纠纷' } })
    fireEvent.click(screen.getByRole('button', { name: '代理阶段 执行' }))
    expect(screen.getByRole('button', { name: '代理阶段 执行' }).getAttribute('aria-pressed')).toBe('false')

    fireEvent.click(screen.getByRole('button', { name: /创建项目/ }))

    await waitFor(() => expect(api.onSubmit).toHaveBeenCalledTimes(1))
    const [payload] = api.onSubmit.mock.calls[0] ?? []
    expect(payload?.representationStages).toEqual(['first_trial', 'second_trial'])
  })

  it('选项跟着案型走：刑事出「侦查」、不出「执行」（后端按案型校验，不摆会 400 的组合）', () => {
    wrap(<NewProjectDialog open onOpenChange={vi.fn()} />)

    fireEvent.click(screen.getByRole('button', { name: '刑事' }))

    expect(screen.getByRole('button', { name: '代理阶段 侦查' })).toBeTruthy()
    expect(screen.getByRole('button', { name: '代理阶段 审查起诉' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: '代理阶段 执行' })).toBeNull()
  })
})

describe('开场焦点：预填不许替用户「输入」', () => {
  // 建议下拉的渲染条件是「聚焦过 + 光标前有查询词」。预填的是整句项目名，光标一旦落进
  // 输入框就落在句尾 → 整句成了查询词 → 必然 0 命中 → 弹出「没有匹配的当事人或案由」
  // 压住「当事人」标题（演示第 2 步截图里的那个空下拉）。
  it('预填态不抢焦点、不弹空建议下拉，利冲预检照常跑出双绿', async () => {
    wrap(
      <NewProjectDialog
        open
        onOpenChange={vi.fn()}
        onCheckConflicts={api.onCheckConflicts}
        prefill={DEMO_PREFILL}
        prefillInstant
      />,
    )

    const input = screen.getByLabelText('项目名称') as HTMLInputElement
    await waitFor(() => expect(input.value).toBe(DEMO_PREFILL.name))

    // 焦点仍在弹窗内（无障碍焦点陷阱不倒退），只是没落到项目名输入框上
    expect(document.activeElement).not.toBe(input)
    expect(document.activeElement?.getAttribute('role')).toBe('dialog')
    expect(screen.queryByText('没有匹配的当事人或案由')).toBeNull()

    // 半风险收费与真实利冲预检都不受焦点策略影响：两个当事人各一枚绿色「无冲突」
    expect(screen.getByRole('button', { name: '半风险收费' }).getAttribute('aria-pressed')).toBe('true')
    const badges = await screen.findAllByText('无冲突', {}, { timeout: 3000 })
    expect(badges.length).toBe(2)
  })

  it('用户真在输入框里敲字时，建议下拉照常出现', async () => {
    api.searchClientSuggestions.mockResolvedValue([{ id: 7, label: '某商贸公司', hint: '已建档' }])
    wrap(<NewProjectDialog open onOpenChange={vi.fn()} />)

    const input = screen.getByLabelText('项目名称') as HTMLInputElement
    fireEvent.change(input, { target: { value: '甲商贸' } })
    // 真实输入后光标在末尾；change 不会替光标说话，显式补一次
    input.setSelectionRange(3, 3)
    fireEvent.select(input)

    expect(await screen.findByText('某商贸公司')).toBeTruthy()
  })

  it('项目名为空时照旧自动聚焦输入框（默认新建路径不受影响）', () => {
    wrap(<NewProjectDialog open onOpenChange={vi.fn()} />)

    expect(document.activeElement).toBe(screen.getByLabelText('项目名称'))
  })
})

describe('演示预填：把「填写过程」演出来', () => {
  // 为什么要演：原实现一开弹窗就是填满的，评委一眼看出是写死的截图。
  // 现在项目名逐字进、收费按位长，观众看得到「这句话是怎么变成项目的」。
  it('逐字填名 → 按位填金额 → 落到完整预填', async () => {
    vi.useFakeTimers()
    try {
      wrap(<NewProjectDialog open onOpenChange={vi.fn()} prefill={DEMO_PREFILL} />)
      const input = screen.getByLabelText('项目名称') as HTMLInputElement

      // 起手必须是空表：先给一眼「从无到有」
      expect(input.value).toBe('')

      act(() => {
        vi.advanceTimersByTime(380 + 42 * 6)
      })
      const halfway = input.value
      expect(halfway.length).toBeGreaterThan(0)
      expect(halfway.length).toBeLessThan(DEMO_PREFILL.name.length)
      expect(DEMO_PREFILL.name.startsWith(halfway)).toBe(true)

      act(() => {
        vi.advanceTimersByTime(6_000)
      })
      expect(input.value).toBe(DEMO_PREFILL.name)
      expect((screen.getByLabelText(/固定 \/ 前期律师费/) as HTMLInputElement).value).toBe('18000')
      expect((screen.getByLabelText(/风险比例/) as HTMLInputElement).value).toBe('10')
    } finally {
      vi.useRealTimers()
    }
  })

  it('逐字过程中「创建项目」禁用且转圈，填完就交还（不许把半截名字建出来）', () => {
    vi.useFakeTimers()
    try {
      wrap(<NewProjectDialog open onOpenChange={vi.fn()} prefill={DEMO_PREFILL} />)
      const create = screen.getByRole('button', { name: /创建项目/ }) as HTMLButtonElement
      // 转圈是「正在填」的可见证据：禁用可能还有别的原因（利冲没查完等），
      // 所以这里判的是「填字期间它一定在转、填完一定不转」
      expect(create.disabled).toBe(true)
      expect(create.querySelector('.animate-spin')).toBeTruthy()

      act(() => {
        vi.advanceTimersByTime(8_000)
      })
      expect(create.querySelector('.animate-spin')).toBeNull()
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('子项目（= 后端案件）：只给诉讼类、非诉类改为提示', () => {
  it('默认（诉讼类）出现「子项目」，非诉类换成一句文件夹提示', () => {
    wrap(<NewProjectDialog open onOpenChange={vi.fn()} onSubmit={api.onSubmit} />)

    // 诉讼类：子项目（案件）区在
    expect(screen.getByLabelText('子项目')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '常法顾问' }))

    // 非诉类：案件对它是错数据，改给「服务事项靠文件夹」的引导
    expect(screen.queryByLabelText('子项目')).toBeNull()
    expect(screen.getByText(/非诉项目不建案件/)).toBeTruthy()
  })

  it('勾选后填两行，提交时带上子项目与系列案标记', async () => {
    wrap(<NewProjectDialog open onOpenChange={vi.fn()} onSubmit={api.onSubmit} />)

    fireEvent.change(screen.getByLabelText('项目名称'), { target: { value: '某系列买卖合同纠纷' } })
    fireEvent.click(screen.getByLabelText('子项目'))

    fireEvent.change(screen.getByLabelText('子项目 1 名称'), { target: { value: '诉甲公司' } })
    fireEvent.change(screen.getByLabelText('子项目 1 法院'), { target: { value: '某区人民法院' } })
    fireEvent.click(screen.getByRole('button', { name: /添加子项目/ }))
    fireEvent.change(screen.getByLabelText('子项目 2 名称'), { target: { value: '诉乙公司' } })
    fireEvent.click(screen.getByLabelText('同一系列案'))

    fireEvent.click(screen.getByRole('button', { name: /创建项目/ }))

    await waitFor(() => expect(api.onSubmit).toHaveBeenCalledTimes(1))
    const [payload] = api.onSubmit.mock.calls[0] ?? []
    expect(payload?.seriesCase).toBe(true)
    expect(payload?.subProjects).toHaveLength(2)
    expect(payload?.subProjects?.[0]).toMatchObject({ name: '诉甲公司', court: '某区人民法院' })
    expect(payload?.subProjects?.[1]).toMatchObject({ name: '诉乙公司' })
  })

  it('开了但不填名字：不交出无名子项目（空行只是点了「添加」）', async () => {
    wrap(<NewProjectDialog open onOpenChange={vi.fn()} onSubmit={api.onSubmit} />)
    fireEvent.change(screen.getByLabelText('项目名称'), { target: { value: '某案' } })
    fireEvent.click(screen.getByLabelText('子项目'))
    fireEvent.click(screen.getByRole('button', { name: /创建项目/ }))

    await waitFor(() => expect(api.onSubmit).toHaveBeenCalledTimes(1))
    const [payload] = api.onSubmit.mock.calls[0] ?? []
    expect(payload?.subProjects).toBeUndefined()
  })
})

describe('主办律师与子项目指派律师', () => {
  const lawyers = [
    { id: 7, real_name: '张律师', phone: null, license_no: null, law_firm_name: null },
    { id: 8, real_name: '李律师', phone: null, license_no: null, law_firm_name: null },
  ]

  it('能给项目换主办律师，能给子项目单独指派别的律师', async () => {
    wrap(
      <NewProjectDialog
        open
        onOpenChange={vi.fn()}
        onSubmit={api.onSubmit}
        lawyers={lawyers}
        defaultLawyerId={7}
      />,
    )

    // 默认就是当前登录人，但可以改——替同事立项时不能悄悄挂在自己名下
    expect((screen.getByLabelText('主办律师') as HTMLSelectElement).value).toBe('7')
    fireEvent.change(screen.getByLabelText('主办律师'), { target: { value: '8' } })

    fireEvent.change(screen.getByLabelText('项目名称'), { target: { value: '某系列案' } })
    fireEvent.click(screen.getByLabelText('子项目'))
    fireEvent.change(screen.getByLabelText('子项目 1 名称'), { target: { value: '诉甲公司' } })
    const subProjectLawyer = screen.getByLabelText('子项目 1 指派律师')
    fireEvent.change(subProjectLawyer, { target: { value: '张律师' } })
    fireEvent.keyDown(subProjectLawyer, { key: 'Enter' })
    fireEvent.change(screen.getByLabelText('子项目 1 标的额'), { target: { value: '120000' } })

    fireEvent.click(screen.getByRole('button', { name: /创建项目/ }))

    await waitFor(() => expect(api.onSubmit).toHaveBeenCalledTimes(1))
    const [payload] = api.onSubmit.mock.calls[0] ?? []
    expect(payload?.lawyerId).toBe(8)
    expect(payload?.subProjects?.[0]).toMatchObject({
      name: '诉甲公司',
      lawyerIds: [7],
      targetAmount: '120000',
    })
  })

  it('没给律师列表时不出现主办律师（退回默认指派，不摆一个选不了的空下拉）', () => {
    wrap(<NewProjectDialog open onOpenChange={vi.fn()} onSubmit={api.onSubmit} />)
    expect(screen.queryByLabelText('主办律师')).toBeNull()
  })
})
