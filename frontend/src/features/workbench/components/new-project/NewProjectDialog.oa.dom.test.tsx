// @vitest-environment jsdom
/**
 * 「项目名称 / OA 案号 共用一个输入框」走完整个对话框（`NewProjectDialog` + `useOaIntake`）。
 *
 * 律师实际要做的动作只有一件：**把案号打进项目名称那一格**（回车或停一下都行）。
 * 所以这里断言的是「输入框里的案号自己变成了案名、其余字段也填好了」，而不是某个接口被调了：
 * 1. 案名 / 类型 / 代理阶段 / 收费 / 当事人全部落到能看到、能改的格子里；
 * 2. 提交载荷带着 OA 关联（案号 + 律所ID + 收案日期）——否则项目建出来是「未建卷」，
 *    律师还得去项目页再导一次，那正是本需求要消掉的那几次点击；
 * 3. 多份卷默认选一份，但「换一个」点了就换（默认是猜的，必须能改）；
 * 4. 普通项目名不会拿去查 OA（误判会拿一个不存在的案子去敲 OA）。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { OaPreviewPayload } from '../../api/oa-link'

const api = vi.hoisted(() => ({
  listCauseDictionary: vi.fn(),
  searchClientSuggestions: vi.fn(),
  searchCauseSuggestions: vi.fn(),
  onSubmit: vi.fn(),
  lookupOa: vi.fn(),
  previewOa: vi.fn(),
}))

vi.mock('../../api/project-name', () => ({
  listCauseDictionary: api.listCauseDictionary,
  searchClientSuggestions: api.searchClientSuggestions,
  searchCauseSuggestions: api.searchCauseSuggestions,
}))

// OA 扫码窗在「登录态失效」时会自己弹出来：这里只别让它真去拉后端浏览器
vi.mock('../../api/conflict', () => ({
  startOaLogin: vi.fn().mockResolvedValue({ state: 'running', message: '', updated_at: 0 }),
  getOaLoginStatus: vi.fn().mockResolvedValue({ state: 'running', message: '', updated_at: 0 }),
}))

import { NewProjectDialog } from './NewProjectDialog'

const CASE_NO = '2026CZG0106'  // privacy-allow：虚构测试夹具（假案号/假案名）
const NAME = '甲商贸诉乙实业劳动仲裁' // privacy-allow 虚构案名

function preview(overrides: Partial<OaPreviewPayload> = {}): OaPreviewPayload {
  return {
    guid: 'g-1',
    detail_url: 'https://ims.example/project/projectView.aspx?keyid=g-1',
    case_number: CASE_NO,
    name: NAME,
    case_type: 'labor',
    start_date: '2026-01-05',
    case_stage: '仲裁',
    representation_stages: ['labor_arbitration'],
    client_side: '申请人',
    responsible_lawyer: '张三',
    fee_mode: 'FIXED',
    // 后端 `_normalize_amount` 回的就是**字符串**
    fixed_amount: '20000.00',
    fee_currency: 'CNY',
    custom_terms: '',
    clients: [{ name: '甲商贸', client_id: 61, client_name: '甲商贸', created: false }],
    opponents: [{ name: '乙实业', client_id: 7, client_name: '乙实业', created: false }],
    co_parties: [],
    third_parties: [],
    auto_create_allowed: true,
    ...overrides,
  }
}

function wrap(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}

function renderDialog(withOa = true) {
  return wrap(
    <NewProjectDialog
      open
      onOpenChange={vi.fn()}
      onSubmit={api.onSubmit}
      onLookupOa={withOa ? api.lookupOa : undefined}
      onPreviewOa={withOa ? api.previewOa : undefined}
    />,
  )
}

function nameInput() {
  return screen.getByLabelText('项目名称') as HTMLInputElement
}

/** 律师的全部动作：把案号打进「项目名称」那一格，回车 */
function importByCaseNo(caseNo = CASE_NO) {
  fireEvent.change(nameInput(), { target: { value: caseNo } })
  fireEvent.keyDown(nameInput(), { key: 'Enter' })
}

beforeEach(() => {
  vi.clearAllMocks()
  api.listCauseDictionary.mockResolvedValue(['劳动合同纠纷'])
  api.searchClientSuggestions.mockResolvedValue([])
  api.searchCauseSuggestions.mockResolvedValue([])
  api.onSubmit.mockResolvedValue(undefined)
  api.lookupOa.mockResolvedValue(['g-1'])
  api.previewOa.mockImplementation((guid: string) => Promise.resolve(preview({ guid })))
})

describe('新建项目：一个输入框，填案号也能立项', () => {
  it('把案号打进「项目名称」→ 内容自己变成案名，类型/阶段/收费/当事人一并填好，提交带上 OA 关联', async () => {
    renderDialog()
    importByCaseNo()

    await waitFor(() => expect(nameInput().value).toBe(NAME))
    // 这一行必须说清「从哪儿来、带了什么」，否则律师不知道表单为什么变了
    expect(screen.getByText(/已从 OA 带出/)).toBeTruthy()
    // 类型 = OA 的仲裁案件 → 劳动仲裁，且算「手选」（之后改项目名不会被推断盖掉）
    expect(screen.getByRole('button', { name: '劳动仲裁' }).getAttribute('aria-pressed')).toBe('true')
    // 代理阶段跟着 OA 的案件阶段走
    expect(screen.getByRole('button', { name: '代理阶段 劳动仲裁' }).getAttribute('aria-pressed')).toBe('true')
    // 收费方式 + 金额（OA 回的是字符串，输入框里显示的就是它）
    expect(screen.getByRole('button', { name: '固定收费' }).getAttribute('aria-pressed')).toBe('true')
    expect((screen.getByLabelText('固定 / 前期律师费（可空）') as HTMLInputElement).value).toBe('20000.00')
    // 当事人分阵营进名册
    expect(screen.getAllByText('甲商贸').length).toBeGreaterThan(0)
    expect(screen.getAllByText('乙实业').length).toBeGreaterThan(0)

    fireEvent.click(screen.getByRole('button', { name: /创建项目/ }))

    await waitFor(() => expect(api.onSubmit).toHaveBeenCalledTimes(1))
    const payload = api.onSubmit.mock.calls[0]?.[0]
    expect(payload.name).toBe(NAME)
    expect(payload.caseType).toBe('labor')
    expect(payload.feeMode).toBe('FIXED')
    expect(payload.fixedAmount).toBe(20000)
    expect(payload.representationStages).toEqual(['labor_arbitration'])
    // 建完要能把 OA 三个字段写回合同（否则项目建出来是「未建卷」）
    expect(payload.oa).toEqual({ caseNo: CASE_NO, guid: 'g-1' })
    // 收案日期用 OA 的，不是「今天」
    expect(payload.startDate).toBe('2026-01-05')
    expect(payload.parties).toEqual([
      { name: '甲商贸', role: 'PRINCIPAL', clientId: 61 },
      { name: '乙实业', role: 'OPPOSING', clientId: 7 },
    ])
  })

  it('停手 700ms 也会自己查（回车不是必须的）', async () => {
    renderDialog()
    fireEvent.change(nameInput(), { target: { value: CASE_NO } })

    await waitFor(() => expect(nameInput().value).toBe(NAME), { timeout: 3000 })
    expect(api.lookupOa).toHaveBeenCalledWith(CASE_NO)
  })

  it('普通项目名不拿去查 OA（误判比漏判贵）', async () => {
    renderDialog()
    fireEvent.change(nameInput(), { target: { value: NAME } })
    fireEvent.keyDown(nameInput(), { key: 'Enter' })

    await new Promise((resolve) => setTimeout(resolve, 900))
    expect(api.lookupOa).not.toHaveBeenCalled()
    expect(nameInput().value).toBe(NAME)
  })

  it('多份卷：默认立案日期最新的那份，「换一个卷」点了就换', async () => {
    api.lookupOa.mockResolvedValue(['g-old', 'g-new'])
    api.previewOa.mockImplementation((guid: string) =>
      Promise.resolve(
        guid === 'g-new'
          ? preview({ guid, name: '新卷案名', start_date: '2026-02-01' })
          : preview({ guid, name: '旧卷案名', start_date: '2024-03-01' }),
      ),
    )
    renderDialog()
    importByCaseNo()

    await waitFor(() => expect(nameInput().value).toBe('新卷案名'))
    expect(screen.getByText(/有 2 份卷/)).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '换一个卷（1）' }))
    fireEvent.click(screen.getByRole('button', { name: /旧卷案名/ }))

    await waitFor(() => expect(nameInput().value).toBe('旧卷案名'))
  })

  it('OA 的阶段与该案型的可用阶段对不上 → 退回默认集，不落一个「一个阶段都没有」的死项目', async () => {
    api.previewOa.mockImplementation((guid: string) =>
      Promise.resolve(
        // OA 是自由文本：「案件阶段」写着劳动仲裁，但案件类别是民商事——两个字段本来就不联动
        preview({ guid, case_type: 'civil', representation_stages: ['labor_arbitration'] }),
      ),
    )
    renderDialog()
    importByCaseNo()

    await waitFor(() => expect(screen.getByRole('button', { name: '民商事' }).getAttribute('aria-pressed')).toBe('true'))
    // 劳动仲裁不在民商事的可用阶段里 → 不落空集，退回民商事默认集（一审 / 二审 / 执行）
    expect(screen.getByRole('button', { name: '代理阶段 一审' }).getAttribute('aria-pressed')).toBe('true')
    expect(screen.queryByRole('button', { name: '代理阶段 劳动仲裁' })).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: /创建项目/ }))
    await waitFor(() => expect(api.onSubmit).toHaveBeenCalledTimes(1))
    expect(api.onSubmit.mock.calls[0]?.[0]?.representationStages).toEqual([
      'first_trial',
      'second_trial',
      'enforcement',
    ])
  })

  it('OA 里没建档的当事人：说清楚「不会被带上」，但不锁住创建（手填照旧能提交）', async () => {
    api.previewOa.mockImplementation((guid: string) =>
      Promise.resolve(
        preview({
          guid,
          clients: [
            { name: '甲商贸', client_id: 61, client_name: '甲商贸', created: false },
            { name: '戊咨询', client_id: null, client_name: '戊咨询', created: false },
          ],
        }),
      ),
    )
    renderDialog()
    importByCaseNo()

    await waitFor(() => expect(screen.getByText(/1 位当事人本地还没有档案/)).toBeTruthy())

    fireEvent.click(screen.getByRole('button', { name: /创建项目/ }))
    await waitFor(() => expect(api.onSubmit).toHaveBeenCalledTimes(1))
    const payload = api.onSubmit.mock.calls[0]?.[0]
    expect(payload.parties).toEqual([
      { name: '甲商贸', role: 'PRINCIPAL', clientId: 61 },
      { name: '戊咨询', role: 'PRINCIPAL', clientId: null },
      { name: '乙实业', role: 'OPPOSING', clientId: 7 },
    ])
  })

  it('查不到就只在这一行说原因：输入的内容不动，「创建项目」也不被锁住', async () => {
    api.lookupOa.mockResolvedValue([])
    renderDialog()
    importByCaseNo()

    await waitFor(() => expect(screen.getByText(`OA 里没有找到案号「${CASE_NO}」对应的案件`)).toBeTruthy())
    expect(nameInput().value).toBe(CASE_NO)
    expect(screen.getByRole('button', { name: /创建项目/ }).hasAttribute('disabled')).toBe(false)
  })

  it('没接那两个端点：填案号就只是填名称，不查、也不冒充查过', async () => {
    renderDialog(false)
    importByCaseNo()

    await new Promise((resolve) => setTimeout(resolve, 900))
    expect(api.lookupOa).not.toHaveBeenCalled()
    expect(nameInput().value).toBe(CASE_NO)
    expect(screen.queryByText(/已从 OA 带出/)).toBeNull()
  })
})
