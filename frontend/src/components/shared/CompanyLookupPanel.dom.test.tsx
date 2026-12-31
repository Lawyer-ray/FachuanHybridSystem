// @vitest-environment jsdom
/**
 * 「查企业」面板（`CompanyLookupPanel`）：法人建档的唯一数据来源。
 *
 * 钉住四条不能破的规矩：
 * 1. **单结果自动回填、多结果必须人工点选**：只有搜索结果恰好 1 条时才自动选中并回填
 *    （同一 query/结果只触发一次）；同名不同分公司极常见（「某某公司」vs「…第一分公司」），
 *    多条结果时绝不能自动取第一条，必须点哪条取哪条。
 * 2. **`existing_client` 不是错误**：命中的是库里同一个信用代码，此时按钮应当是「挂到本项目」，
 *    而不是再建一条重复客户档案（多出来的是一条假客户，后面查利冲会把它当老客户）。
 * 3. **不吞错误**：企业接口没配 / 网络不通时要原样透出原因，并给「重试」这条下一步；
 *    点选候选后取资料的失败同样要透出原因，且不能把候选列表顶掉（再点即重试）。
 * 4. **数据源一次只查一个，且选择会被记住**：企查查与天眼查收录范围不同，混查对不上档案。
 *    切换数据源时，上一次慢查询晚回来**不许**覆盖新数据源的结果（否则律师点选的是天眼查
 *    的候选、取回的却是企查查的档案）。
 *
 * 只把两个 api 函数换成桩（`searchCompanies` / `prefillCompany`），数据源常量用真实的，
 * 免得测试替身自己编一套 provider 值。实现已下沉到 `@/lib/enterprise-lookup`（当事人库的
 * 建档弹窗与工作台共用一份），桩就打在那条边界上。
 */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({ searchCompanies: vi.fn(), prefillCompany: vi.fn() }))

vi.mock('@/lib/enterprise-lookup', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  searchCompanies: api.searchCompanies,
  prefillCompany: api.prefillCompany,
}))

import type { ClientPrefill, CompanyPrefillResult } from '@/lib/enterprise-lookup'
import { CompanyLookupPanel } from './CompanyLookupPanel'

const PREFILL: ClientPrefill = {
  client_type: 'legal',
  name: '某乙贸易有限公司',
  id_number: '91440101MA5CCCCCCC',
  legal_representative: '周某某',
  address: '广州市海珠区某某路 9 号',
  phone: '020-11111111',  // privacy-allow：测试夹具（虚构数据，非真实当事人/案号/电话）
}

const prefillResult = (existing: CompanyPrefillResult['existing_client']): CompanyPrefillResult => ({
  provider: 'qichacha',
  prefill: PREFILL,
  existing_client: existing,
})

function renderPanel(over: { keyword?: string; disabled?: boolean } = {}) {
  const onPick = vi.fn()
  const onBack = vi.fn()
  render(
    <CompanyLookupPanel keyword={over.keyword ?? '某乙'} disabled={over.disabled} onPick={onPick} onBack={onBack} />,
  )
  return { onPick, onBack }
}

const CANDIDATE_A = {
  company_id: 'c1',
  company_name: '某乙贸易有限公司',
  legal_person: '周某某',
  status: '在营',
  establish_date: '',
  registered_capital: '',
  phone: '',
}
const CANDIDATE_B = {
  company_id: 'c2',
  company_name: '某乙第一分公司',
  legal_person: '',
  status: '在营',
  establish_date: '',
  registered_capital: '',
  phone: '',
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  api.searchCompanies.mockResolvedValue([CANDIDATE_A, CANDIDATE_B])
  api.prefillCompany.mockResolvedValue(prefillResult(null))
})

describe('CompanyLookupPanel 查询', () => {
  it('默认查企查查，先给「查询中…」再给候选（一次只查一个数据源）', async () => {
    renderPanel()

    expect(screen.getByText(/查询中…/)).toBeTruthy()
    expect(await screen.findByText('某乙贸易有限公司')).toBeTruthy()

    expect(api.searchCompanies).toHaveBeenCalledWith('某乙', { provider: 'qichacha' })
    expect((screen.getByLabelText('企业数据源') as HTMLSelectElement).value).toBe('qichacha')
    expect(screen.getByText('查企业 · 某乙')).toBeTruthy()
    // 两条结果不自动回填
    expect(api.prefillCompany).not.toHaveBeenCalled()
  })

  it('记住上次选的数据源：localStorage 里是天眼查就直接用天眼查查', async () => {
    localStorage.setItem('wb-enterprise-provider', 'tianyancha')
    renderPanel()

    await screen.findByText('某乙贸易有限公司')

    expect((screen.getByLabelText('企业数据源') as HTMLSelectElement).value).toBe('tianyancha')
    expect(api.searchCompanies).toHaveBeenCalledWith('某乙', { provider: 'tianyancha' })
  })

  it('localStorage 里是脏值：回落企查查（不把未知 provider 发给后端）', async () => {
    localStorage.setItem('wb-enterprise-provider', 'qcc-legacy')
    renderPanel()

    await screen.findByText('某乙贸易有限公司')

    expect((screen.getByLabelText('企业数据源') as HTMLSelectElement).value).toBe('qichacha')
    expect(api.searchCompanies).toHaveBeenCalledWith('某乙', { provider: 'qichacha' })
  })

  it('切换数据源：写回 localStorage，并按新数据源重查一次', async () => {
    renderPanel()
    await screen.findByText('某乙贸易有限公司')

    fireEvent.change(screen.getByLabelText('企业数据源'), { target: { value: 'tianyancha' } })

    await waitFor(() => expect(api.searchCompanies).toHaveBeenCalledWith('某乙', { provider: 'tianyancha' }))
    expect(localStorage.getItem('wb-enterprise-provider')).toBe('tianyancha')
  })

  it('切数据源时上一次慢查询晚回来，不许覆盖新数据源的结果', async () => {
    const pending: Record<string, (v: never[]) => void> = {}
    api.searchCompanies.mockImplementation(
      (_kw: string, opts: { provider?: string }) =>
        new Promise((resolve) => (pending[opts.provider ?? ''] = resolve)),
    )
    renderPanel()

    fireEvent.change(screen.getByLabelText('企业数据源'), { target: { value: 'tianyancha' } })

    await act(async () => {
      pending.tianyancha?.([
        {
          company_id: 't1',
          company_name: '天眼查回来的某丁厂',
          legal_person: '',
          status: '',
          establish_date: '',
          registered_capital: '',
          phone: '',
        },
        CANDIDATE_B,
      ] as never[])
    })
    expect(screen.getByText('天眼查回来的某丁厂')).toBeTruthy()

    await act(async () => {
      pending.qichacha?.([
        {
          company_id: 'c9',
          company_name: '企查查的旧结果',
          legal_person: '',
          status: '',
          establish_date: '',
          registered_capital: '',
          phone: '',
        },
      ] as never[])
    })

    expect(screen.getByText('天眼查回来的某丁厂')).toBeTruthy()
    expect(screen.queryByText('企查查的旧结果')).toBeNull()
  })

  it('旧数据源晚到的**失败**同样被丢掉（不能把已切走的源的报错贴在当前结果上）', async () => {
    const pending: Record<string, { resolve: (v: never[]) => void; reject: (e: Error) => void }> = {}
    api.searchCompanies.mockImplementation(
      (_kw: string, opts: { provider?: string }) =>
        new Promise((resolve, reject) => (pending[opts.provider ?? ''] = { resolve, reject })),
    )
    renderPanel()

    fireEvent.change(screen.getByLabelText('企业数据源'), { target: { value: 'tianyancha' } })

    await act(async () => {
      pending.tianyancha?.resolve([
        {
          company_id: 't1',
          company_name: '天眼查回来的某丁厂',
          legal_person: '',
          status: '',
          establish_date: '',
          registered_capital: '',
          phone: '',
        },
        CANDIDATE_B,
      ] as never[])
    })

    await act(async () => {
      pending.qichacha?.reject(new Error('企查查网关超时'))
    })

    expect(screen.getByText('天眼查回来的某丁厂')).toBeTruthy()
    expect(screen.queryByText(/没查成：/)).toBeNull()
  })

  it('候选行把法人 / 状态拼成一行；缺名称时说「（无名称）」；两者都没有就不出第二行', async () => {
    api.searchCompanies.mockResolvedValue([
      {
        company_id: 'c1',
        company_name: '某乙贸易有限公司',
        legal_person: '周某某',
        status: '在营',
        establish_date: '',
        registered_capital: '',
        phone: '',
      },
      {
        company_id: 'c2',
        company_name: '',
        legal_person: '',
        status: '',
        establish_date: '',
        registered_capital: '',
        phone: '',
      },
    ])
    renderPanel()

    expect(await screen.findByText('法人 周某某 · 在营')).toBeTruthy()
    expect(screen.getByText('（无名称）')).toBeTruthy()
    // 只有一条候选带法人/状态：第二行不该为「空信息」也占一行
    expect(screen.queryAllByText(/^法人 /)).toHaveLength(1)
  })

  it('只有状态没有法人 / 没有 company_id 的候选也能正常列出', async () => {
    api.searchCompanies.mockResolvedValue([
      {
        company_id: '',
        company_name: '某乙第一分公司',
        legal_person: '',
        status: '注销',
        establish_date: '',
        registered_capital: '',
        phone: '',
      },
      CANDIDATE_A,
    ])
    renderPanel()

    expect(await screen.findByText('注销')).toBeTruthy()
    expect(screen.getByText('某乙第一分公司')).toBeTruthy()
  })

  it('存储不可用（SSR / 隐私模式）：照旧查企业，切数据源也不崩', async () => {
    const descriptor = Object.getOwnPropertyDescriptor(window, 'localStorage')
    Object.defineProperty(window, 'localStorage', { configurable: true, value: undefined })
    try {
      renderPanel()
      expect(await screen.findByText('某乙贸易有限公司')).toBeTruthy()
      expect((screen.getByLabelText('企业数据源') as HTMLSelectElement).value).toBe('qichacha')

      // 写回偏好会直接跳过：没有存储不等于不能切源
      fireEvent.change(screen.getByLabelText('企业数据源'), { target: { value: 'tianyancha' } })
      await waitFor(() => expect(api.searchCompanies).toHaveBeenCalledWith('某乙', { provider: 'tianyancha' }))
    } finally {
      if (descriptor) Object.defineProperty(window, 'localStorage', descriptor)
    }
  })

  it('一条都没搜到：给出「换个短一点的关键词」而不是空白', async () => {
    api.searchCompanies.mockResolvedValue([])
    renderPanel()

    expect(await screen.findByText('没查到，换个短一点的关键词试试')).toBeTruthy()
  })

  it('接口失败：原样透出原因并可重试（重试成功后回到候选列表）', async () => {
    api.searchCompanies.mockRejectedValueOnce(new Error('企业数据源未配置'))
    renderPanel()

    expect(await screen.findByText('没查成：企业数据源未配置')).toBeTruthy()

    api.searchCompanies.mockResolvedValueOnce([
      {
        company_id: 'c1',
        company_name: '某乙贸易有限公司',
        legal_person: '',
        status: '',
        establish_date: '',
        registered_capital: '',
        phone: '',
      },
    ])
    fireEvent.click(screen.getByRole('button', { name: '重试' }))

    expect(await screen.findByText('某乙贸易有限公司')).toBeTruthy()
    expect(screen.queryByText('没查成：企业数据源未配置')).toBeNull()
  })
})

describe('CompanyLookupPanel 取企业资料', () => {
  it('多条结果点卡片即回填：库里已有同一法人 → 直接挂上（不再有「挂到本项目」按钮）', async () => {
    api.prefillCompany.mockResolvedValue(prefillResult({ id: 12, name: '某乙贸易有限公司' }))
    const { onPick } = renderPanel()

    fireEvent.click(await screen.findByText('某乙贸易有限公司'))

    expect(api.prefillCompany).toHaveBeenCalledWith('c1', { provider: 'qichacha' })
    expect(await screen.findByText('库里已有该法人，直接挂上')).toBeTruthy()
    expect(screen.getByText(/法人 周某某/)).toBeTruthy()
    expect(onPick).toHaveBeenCalledWith({
      prefill: PREFILL,
      existingClientId: 12,
      companyName: '某乙贸易有限公司',
    })
    expect(screen.queryByRole('button', { name: '挂到本项目' })).toBeNull()
    expect(screen.queryByRole('button', { name: '建档并添加' })).toBeNull()
  })

  it('多条结果点卡片即回填：库里没有 → onPick existingClientId 传 null，且不渲染「填入表单」', async () => {
    api.prefillCompany.mockResolvedValue(prefillResult(null))
    const { onPick } = renderPanel()

    fireEvent.click(await screen.findByText('某乙贸易有限公司'))

    await waitFor(() =>
      expect(onPick).toHaveBeenCalledWith({
        prefill: PREFILL,
        existingClientId: null,
        companyName: '某乙贸易有限公司',
      }),
    )
    expect(screen.queryByRole('button', { name: '填入表单' })).toBeNull()
    expect(screen.queryByRole('button', { name: '建档并添加' })).toBeNull()
  })

  it('预填回来是空资料：明说「企业资料为空」，不亮一行空白', async () => {
    api.prefillCompany.mockResolvedValue({
      provider: 'qichacha',
      prefill: { ...PREFILL, name: '某乙贸易有限公司', legal_representative: '', id_number: '', address: '' },
      existing_client: null,
    })
    renderPanel()

    fireEvent.click(await screen.findByText('某乙贸易有限公司'))

    expect(await screen.findByText('企业资料为空')).toBeTruthy()
  })

  it('取资料失败：原因显示在候选列表里，不出预填卡片，候选仍可点、再点一次能取回资料', async () => {
    api.prefillCompany.mockRejectedValue(new Error('企查查返回异常'))
    renderPanel()

    const row = () => screen.getByText('某乙贸易有限公司').closest('button') as HTMLButtonElement
    fireEvent.click(await screen.findByText('某乙贸易有限公司'))

    // 失败原因必须看得见：只在 `phase === 'error'` 分支渲染的话，这里只会「转圈停掉、什么都不说」
    expect(await screen.findByText('没查成：企查查返回异常')).toBeTruthy()
    // 不许假装取到了资料（没有预填卡片）
    expect(screen.queryByText('库里已有该法人，直接挂上')).toBeNull()
    expect(screen.queryByText('已选中')).toBeNull()
    // 错误不许把候选列表顶掉：重试就是再点一次同一条
    expect(screen.getByText('某乙贸易有限公司')).toBeTruthy()
    await waitFor(() => expect(row().disabled).toBe(false))

    api.prefillCompany.mockResolvedValueOnce(prefillResult(null))
    fireEvent.click(row())

    expect(await screen.findByText(/法人 周某某/)).toBeTruthy()
    expect(screen.queryByText('没查成：企查查返回异常')).toBeNull()
    expect(api.prefillCompany).toHaveBeenCalledTimes(2)
  })

  it('取资料期间其它候选不可点（避免连点两条，档案建到别人身上）', async () => {
    let resolve: (v: CompanyPrefillResult) => void = () => {}
    api.prefillCompany.mockReturnValue(new Promise((r) => (resolve = r)))
    api.searchCompanies.mockResolvedValue([
      {
        company_id: 'c1',
        company_name: '某乙贸易有限公司',
        legal_person: '',
        status: '',
        establish_date: '',
        registered_capital: '',
        phone: '',
      },
      {
        company_id: 'c2',
        company_name: '某乙第一分公司',
        legal_person: '',
        status: '',
        establish_date: '',
        registered_capital: '',
        phone: '',
      },
    ])
    renderPanel()

    fireEvent.click(await screen.findByText('某乙贸易有限公司'))

    const other = () => screen.getByText('某乙第一分公司').closest('button') as HTMLButtonElement
    expect(other().disabled).toBe(true)

    await act(async () => {
      resolve(prefillResult(null))
    })
    expect(await screen.findByText(/法人 周某某/)).toBeTruthy()

    // 「换一个」回来之后 busy 已复位，不会把候选列表永久锁死
    fireEvent.click(screen.getByText('换一个'))
    expect(other().disabled).toBe(false)
  })

  it('「换一个」回到候选列表，「返回检索」把控制权交回搜索', async () => {
    api.prefillCompany.mockResolvedValue(prefillResult(null))
    const { onBack } = renderPanel()

    fireEvent.click(await screen.findByText('某乙贸易有限公司'))
    expect(await screen.findByText(/法人 周某某/)).toBeTruthy()

    fireEvent.click(screen.getByText('换一个'))
    expect(screen.queryByText('法人 周某某')).toBeNull()
    expect(screen.getByText('某乙贸易有限公司')).toBeTruthy()

    fireEvent.click(screen.getByText('返回检索'))
    expect(onBack).toHaveBeenCalledTimes(1)
  })

  it('disabled 时数据源下拉与候选都不可操作', async () => {
    renderPanel({ disabled: true })

    expect((screen.getByLabelText('企业数据源') as HTMLSelectElement).disabled).toBe(true)
    const candidate = (await screen.findByText('某乙贸易有限公司')).closest('button') as HTMLButtonElement
    expect(candidate.disabled).toBe(true)
  })

  it('单结果自动回填：搜索只返回 1 条 → 自动调用 onPick 且不渲染「填入表单」，只触发一次', async () => {
    api.searchCompanies.mockResolvedValue([CANDIDATE_A])
    api.prefillCompany.mockResolvedValue(prefillResult(null))
    const { onPick } = renderPanel()

    await waitFor(() =>
      expect(onPick).toHaveBeenCalledWith({
        prefill: PREFILL,
        existingClientId: null,
        companyName: '某乙贸易有限公司',
      }),
    )
    expect(api.prefillCompany).toHaveBeenCalledTimes(1)
    expect(screen.getByText('已自动填入')).toBeTruthy()
    expect(screen.queryByRole('button', { name: '填入表单' })).toBeNull()
    expect(screen.queryByRole('button', { name: '建档并添加' })).toBeNull()
    // 不重复触发：再等一拍仍然只有一次
    await new Promise((r) => setTimeout(r, 30))
    expect(onPick).toHaveBeenCalledTimes(1)
  })

  it('多结果：渲染多张可点卡片，点卡片才回填，不自动调用 onPick', async () => {
    const { onPick } = renderPanel()
    expect(await screen.findByText('某乙贸易有限公司')).toBeTruthy()
    expect(screen.getByText('某乙第一分公司')).toBeTruthy()
    expect(api.prefillCompany).not.toHaveBeenCalled()
    expect(onPick).not.toHaveBeenCalled()

    fireEvent.click(screen.getByText('某乙第一分公司'))
    await waitFor(() => expect(api.prefillCompany).toHaveBeenCalledWith('c2', { provider: 'qichacha' }))
    expect(onPick).toHaveBeenCalledTimes(1)
  })

  it('结果卡可键盘聚焦（原生 button）且有 aria-label', async () => {
    renderPanel()
    const card = (await screen.findByText('某乙贸易有限公司')).closest('button') as HTMLButtonElement
    expect(card.tagName).toBe('BUTTON')
    expect(card.getAttribute('aria-label')).toContain('点击即回填')
  })

  it('library context 命中 existing_client：单结果自动取资料后只给「打开已有档案」链接，不调用 onPick', async () => {
    api.searchCompanies.mockResolvedValue([CANDIDATE_A])
    api.prefillCompany.mockResolvedValue(prefillResult({ id: 42, name: '某乙贸易有限公司' }))
    const onPick = vi.fn()
    render(<CompanyLookupPanel keyword="某乙" context="library" onPick={onPick} onBack={vi.fn()} />)

    const link = await screen.findByRole('link', { name: '打开已有档案' })
    expect(link.getAttribute('href')).toBe('/clients/42')
    expect(onPick).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: '填入表单' })).toBeNull()
  })

  it('disabled 时单结果不自动回填', async () => {
    api.searchCompanies.mockResolvedValue([CANDIDATE_A])
    const { onPick } = renderPanel({ disabled: true })
    expect(await screen.findByText('某乙贸易有限公司')).toBeTruthy()
    expect(api.prefillCompany).not.toHaveBeenCalled()
    expect(onPick).not.toHaveBeenCalled()
  })
})
