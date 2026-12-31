// @vitest-environment jsdom
/**
 * 「添加当事人」的两条入口（`PartyPicker`）：搜客户库挂已有档案 / 现场新增。
 *
 * 钉住四条：
 * 1. **Enter 绝不能冒泡到表单**：本组件渲染在编辑页的 `<form>` 里，回车默认会触发「保存」，
 *    把打了半截的字段端出去。所以输入框一律 `preventDefault`，回车只用来挂第一个可选候选。
 * 2. **已添加（`excludeIds`）的候选要禁用并标「已添加」**：撞 (合同, 客户) 唯一约束之前就先
 *    拦住，同时律师能看出来「这个人已经在项目上了」，不会以为搜不到。
 * 3. **身份（委托人 / 受益人 / 对方当事人）随点选一起交出去**：容器只凭它定 `is_our_client`，
 *    选错一侧就把对方当事人写成本所客户。
 * 4. **客户库里一条都没有时才提「查企业」**：检索中就亮出企业入口会诱导误点（企业接口更慢、
 *    还要挑主体）。本域检索接口 mock 掉，企业面板的两个接口也是。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  searchPartyClients: vi.fn(),
  searchPartyCompanies: vi.fn(),
  prefillPartyCompany: vi.fn(),
}))

vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  searchPartyClients: api.searchPartyClients,
}))

// 企业面板（`components/shared/CompanyLookupPanel`）直接打 `@/lib/enterprise-lookup`，
// 桩就落在那条边界上；两个 spy 名字沿用本档既有的叫法。
vi.mock('@/lib/enterprise-lookup', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  searchCompanies: api.searchPartyCompanies,
  prefillCompany: api.prefillPartyCompany,
}))

import type { PartyClientHit } from '../../api'
import { PartyPicker } from './PartyPicker'

const OUR_CLIENT: PartyClientHit = { id: 1, name: '甲商贸', is_our_client: true }
const OTHER_SIDE: PartyClientHit = { id: 2, name: '乙实业' }

/** 检索走 `useTypeaheadSearch` → react-query，必须包一层 Provider */
function renderWithClient(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}

function renderPicker(over: Partial<Parameters<typeof PartyPicker>[0]> = {}) {
  const onPick = vi.fn()
  const onAddFromCompany = vi.fn()
  const onCreateManual = vi.fn()
  renderWithClient(
    <PartyPicker
      excludeIds={new Set()}
      onPick={onPick}
      onAddFromCompany={onAddFromCompany}
      onCreateManual={onCreateManual}
      {...over}
    />,
  )
  return { onPick, onAddFromCompany, onCreateManual }
}

const combobox = () => screen.getByLabelText('搜索当事人')

/** 输入关键词并等过防抖窗口（`useTypeaheadSearch` 默认 250ms） */
async function typeKeyword(text: string) {
  fireEvent.change(combobox(), { target: { value: text } })
  // 第一拍过防抖窗口（250ms），第二拍冲掉 react-query 的通知调度（setTimeout 0）
  await act(async () => {
    await vi.advanceTimersByTimeAsync(300)
  })
  await act(async () => {
    await vi.advanceTimersByTimeAsync(50)
  })
  // 防抖已经落地：后面按真实计时器等 DOM（假计时器下 findBy/waitFor 不会自己往前走）
  vi.useRealTimers()
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.clearAllMocks()
  api.searchPartyClients.mockResolvedValue([OUR_CLIENT, OTHER_SIDE])
  api.searchPartyCompanies.mockResolvedValue([])
  api.prefillPartyCompany.mockResolvedValue({
    provider: 'qichacha',
    prefill: {
      client_type: 'legal',
      name: '某丙建设有限公司',
      id_number: '91440101MA5EEEEEEE',
      legal_representative: '吴某某',
      address: '',
      phone: '',
    },
    existing_client: null,
  })
})

afterEach(() => {
  vi.useRealTimers()
})

describe('PartyPicker 搜客户库', () => {
  it('没注入 searchClients 时用本域接口，命中按「我方 / 对方」标注', async () => {
    renderPicker()

    await typeKeyword('甲')

    expect(api.searchPartyClients).toHaveBeenCalledTimes(1)
    expect(api.searchPartyClients.mock.calls[0]?.[0]).toBe('甲')
    expect(screen.getByRole('option', { name: /甲商贸/ }).textContent).toContain('我方')
    expect(screen.getByRole('option', { name: /乙实业/ }).textContent).toContain('对方')
  })

  it('已挂在项目上的候选标「已添加」且不可点（不撞唯一约束）', async () => {
    renderPicker({ excludeIds: new Set([2]) })

    await typeKeyword('某')

    expect((screen.getByRole('option', { name: /乙实业/ }) as HTMLButtonElement).disabled).toBe(true)
    expect(screen.getByRole('option', { name: /乙实业/ }).textContent).toContain('已添加')
    expect((screen.getByRole('option', { name: /甲商贸/ }) as HTMLButtonElement).disabled).toBe(false)
  })

  it('点候选：按当前身份挂上，并收起下拉、清空输入', async () => {
    const { onPick } = renderPicker()
    await typeKeyword('甲')

    // 真实点选前先 mousedown（组件在那里 preventDefault，别让输入框先失焦收起下拉）
    fireEvent.mouseDown(screen.getByRole('option', { name: /甲商贸/ }))
    fireEvent.click(screen.getByRole('option', { name: /甲商贸/ }))

    expect(onPick).toHaveBeenCalledWith(OUR_CLIENT, 'PRINCIPAL')
    expect((combobox() as HTMLInputElement).value).toBe('')
    expect(screen.queryByRole('option')).toBeNull()
  })

  it('先改身份再点：交出的是新的那一档（对方当事人）', async () => {
    const { onPick } = renderPicker()
    await typeKeyword('乙')

    fireEvent.change(screen.getByLabelText('新当事人身份'), { target: { value: 'OPPOSING' } })
    fireEvent.click(screen.getByRole('option', { name: /乙实业/ }))

    expect(onPick).toHaveBeenCalledWith(OTHER_SIDE, 'OPPOSING')
  })

  it('身份下拉可覆盖命中客户档案的默认身份', async () => {
    const { onPick } = renderPicker()
    await typeKeyword('乙')

    fireEvent.change(screen.getByLabelText('新当事人身份'), { target: { value: 'PRINCIPAL' } })
    fireEvent.click(screen.getByRole('option', { name: /乙实业/ }))

    expect(onPick).toHaveBeenCalledWith(OTHER_SIDE, 'PRINCIPAL')
  })

  it('客户库里一条都没命中：提示「可以查企业，或点右边新增当事人」', async () => {
    api.searchPartyClients.mockResolvedValue([])
    renderPicker()

    await typeKeyword('某丙')

    expect(screen.getByText(/客户库里没有「某丙」，可以查企业/)).toBeTruthy()
  })
})

describe('PartyPicker 回车与收起', () => {
  it('回车不提交外层表单，而是按命中档案的我方标记选择第一个候选', async () => {
    const onSubmit = vi.fn((e: React.FormEvent) => e.preventDefault())
    const onPick = vi.fn()
    renderWithClient(
      <form onSubmit={onSubmit}>
        <PartyPicker
          excludeIds={new Set([1])}
          onPick={onPick}
          onAddFromCompany={vi.fn()}
          onCreateManual={vi.fn()}
        />
      </form>,
    )
    await typeKeyword('某')

    fireEvent.keyDown(combobox(), { key: 'Enter' })

    expect(onSubmit).not.toHaveBeenCalled()
    // 第一个候选（甲商贸）已挂在项目上，回车应挂下一个可选候选
    expect(onPick).toHaveBeenCalledWith(OTHER_SIDE, 'OPPOSING')
  })

  it('回车在没有可选候选时什么都不做（也不会把表单提交掉）', async () => {
    const onSubmit = vi.fn((e: React.FormEvent) => e.preventDefault())
    const onPick = vi.fn()
    renderWithClient(
      <form onSubmit={onSubmit}>
        <PartyPicker
          excludeIds={new Set([1, 2])}
          onPick={onPick}
          onAddFromCompany={vi.fn()}
          onCreateManual={vi.fn()}
        />
      </form>,
    )
    await typeKeyword('某')

    fireEvent.keyDown(combobox(), { key: 'Enter' })

    expect(onPick).not.toHaveBeenCalled()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('Escape 收起下拉（输入仍在，方便继续改关键词）', async () => {
    renderPicker()
    await typeKeyword('甲')

    fireEvent.keyDown(combobox(), { key: 'Escape' })

    expect(screen.queryByRole('option')).toBeNull()
    expect((combobox() as HTMLInputElement).value).toBe('甲')

    // 点回输入框就能重新看到候选（不必再改一个字才展开）
    fireEvent.focus(combobox())
    expect(screen.getByRole('option', { name: /甲商贸/ })).toBeTruthy()
  })

  it('点输入框外面收起下拉', async () => {
    renderPicker()
    await typeKeyword('甲')
    expect(screen.getByRole('option', { name: /甲商贸/ })).toBeTruthy()

    fireEvent.mouseDown(document.body)

    expect(screen.queryByRole('option')).toBeNull()
  })
})

describe('PartyPicker 查企业与新增当事人', () => {
  it('「查企业」切到企业面板，「返回检索」回到搜索', async () => {
    const { onPick } = renderPicker()
    await typeKeyword('某丙')

    fireEvent.click(screen.getByRole('button', { name: /查企业/ }))

    // 在企业面板里回车不许顺手把客户库候选挂上（此时候选根本不在屏幕上）
    fireEvent.keyDown(combobox(), { key: 'Enter' })
    expect(onPick).not.toHaveBeenCalled()

    expect(await screen.findByText('查企业 · 某丙')).toBeTruthy()
    expect(api.searchPartyCompanies).toHaveBeenCalledWith('某丙', { provider: 'qichacha' })

    fireEvent.click(screen.getByText('返回检索'))

    expect(screen.queryByText('查企业 · 某丙')).toBeNull()
    expect(screen.getByLabelText('新当事人身份')).toBeTruthy()
  })

  it('查企业选中后：把工商档案与当前身份交出去并收起', async () => {
    api.searchPartyCompanies.mockResolvedValue([
      {
        company_id: 'c1',
        company_name: '某丙建设有限公司',
        legal_person: '吴某某',
        status: '在营',
        establish_date: '',
        registered_capital: '',
        phone: '',
      },
    ])
    const { onAddFromCompany } = renderPicker()
    await typeKeyword('某丙')

    // 身份在搜索态里选好（企业面板里没有那个下拉）
    fireEvent.change(screen.getByLabelText('新当事人身份'), { target: { value: 'OPPOSING' } })
    fireEvent.click(screen.getByRole('button', { name: /查企业/ }))
    // 唯一结果自动选中并回填（不再需要点卡片 + 点「建档并添加」）
    await waitFor(() => expect(onAddFromCompany).toHaveBeenCalled())

    expect(onAddFromCompany).toHaveBeenCalledWith({
      prefill: expect.objectContaining({ name: '某丙建设有限公司' }),
      existingClientId: null,
      companyName: '某丙建设有限公司',
      role: 'OPPOSING',
    })
    expect(screen.queryByText('查企业 · 某丙')).toBeNull()
  })

  it('新增当事人：默认带输入框里的名字与当前身份，提交后关窗、清空输入', async () => {
    const { onCreateManual } = renderPicker()
    await typeKeyword('某丁')

    fireEvent.click(screen.getByRole('button', { name: /新增当事人/ }))
    expect((screen.getByLabelText('当事人名称') as HTMLInputElement).value).toBe('某丁')

    fireEvent.click(screen.getByRole('button', { name: '建档并添加' }))

    await waitFor(() =>
      expect(onCreateManual).toHaveBeenCalledWith({ name: '某丁', clientType: 'natural', role: 'PRINCIPAL' }),
    )
    expect(screen.queryByLabelText('当事人名称')).toBeNull()
    expect((combobox() as HTMLInputElement).value).toBe('')
  })

  it('新增当事人弹窗里点「取消」：只关窗，不清空已经打好的关键词', async () => {
    const { onCreateManual } = renderPicker()
    await typeKeyword('某丁')

    fireEvent.click(screen.getByRole('button', { name: /新增当事人/ }))
    fireEvent.click(screen.getByRole('button', { name: '取消' }))

    expect(onCreateManual).not.toHaveBeenCalled()
    expect(screen.queryByLabelText('当事人名称')).toBeNull()
    expect((combobox() as HTMLInputElement).value).toBe('某丁')
  })

  it('disabled：搜索框与新增按钮都不可用（项目已提交中的状态）', () => {
    renderPicker({ disabled: true })

    expect((combobox() as HTMLInputElement).disabled).toBe(true)
    expect((screen.getByRole('button', { name: /新增当事人/ }) as HTMLButtonElement).disabled).toBe(true)
  })
})
