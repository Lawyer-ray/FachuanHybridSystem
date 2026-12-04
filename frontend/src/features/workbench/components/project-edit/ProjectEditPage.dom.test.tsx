// @vitest-environment jsdom
/**
 * 项目编辑页的接线测试（jsdom）。
 *
 * 钉住的是「这一页会不会写错数据」，不是排版：
 * - 只提交改过的字段；没改动时保存不可点；
 * - 收费改动必须先过二次确认，确认后带 `confirm_finance=true`
 *   （不带的话后端直接 400「关键财务操作需二次确认」）；
 * - 校验不通过时一个请求都不许发；
 * - 保存成功要回详情页，并把新值写进详情页用的同一个缓存键；
 * - 当事人是**即时生效**的独立资源：选中/查企业建档/手动建档/移除各发一次请求，不掺进 PUT；
 *   而且检索框里的回车绝不能把整个表单提交出去；
 * - 法人客户建档必须带上法定代表人（后端硬校验，缺了就是 400）；
 * - 挂上当事人后会自动跑利冲预查，命中在办案件要给出红色提示。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  getContract: vi.fn(),
  updateContract: vi.fn(),
  searchPartyClients: vi.fn(),
  searchPartyCompanies: vi.fn(),
  prefillPartyCompany: vi.fn(),
  recognizeIdentityDoc: vi.fn(),
  addContractParty: vi.fn(),
  removeContractParty: vi.fn(),
  createPartyClient: vi.fn(),
}))
vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  ...api,
}))
// 证件识别的实现已下沉到 `@/lib/identity-doc`（当事人库与工作台共用一份），
// 弹窗里的识别面板从那里拿端点，桩也要打在那条边界上。
vi.mock('@/lib/identity-doc', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/identity-doc')>()),
  recognizeIdentityDoc: api.recognizeIdentityDoc,
}))
// 查企业面板同理：`components/shared/CompanyLookupPanel` 直接打 `@/lib/enterprise-lookup`
vi.mock('@/lib/enterprise-lookup', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/enterprise-lookup')>()),
  searchCompanies: api.searchPartyCompanies,
  prefillCompany: api.prefillPartyCompany,
}))

/** 利冲预查（`api/conflict`）单独 mock：组件自己发请求，不走 barrel */
const conflict = vi.hoisted(() => ({
  checkConflicts: vi.fn(),
  startOaLogin: vi.fn(),
  getOaLoginStatus: vi.fn(),
  // 扫码窗从 `@/lib/oa-login` 取这个纯函数拼 data URL；少一个键会直接 TypeError
  qrDataUrl: (s: { qr_png?: string | null } | null) =>
    s?.qr_png ? `data:image/png;base64,${s.qr_png}` : null,
}))
vi.mock('../../api/conflict', () => conflict)
// 扫码窗已上提到 `components/shared/OaLoginDialog`，它直接引 `@/lib/oa-login`，
// 所以同一份 spy 要在两个模块边界上都挂一次
vi.mock('@/lib/oa-login', () => conflict)

const nav = vi.hoisted(() => ({ navigate: vi.fn() }))
vi.mock('react-router', async (importOriginal) => {
  const actual = await importOriginal<typeof import('react-router')>()
  return { ...actual, useNavigate: () => nav.navigate }
})

const toastMock = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))
vi.mock('sonner', () => ({ toast: toastMock }))

import type { ContractListItem } from '../../types'
import { ProjectEditPage } from './ProjectEditPage'

const CONTRACT = {
  id: 7,
  name: '某银行与某公司金融借款合同纠纷诉讼委托合同',
  case_type: 'civil',
  status: 'active',
  specified_date: '2026-03-11',
  start_date: '2026-03-11',
  end_date: null,
  is_filed: false,
  fee_mode: '固定收费',
  fixed_amount: '50000.00',
  risk_rate: null,
  custom_terms: '',
  representation_stages: ['一审'],
  contract_parties: [],
} as unknown as ContractListItem

/** 带当事人的变体：改身份 / 移除都以服务端数据为准 */
const CONTRACT_WITH_PARTIES = {
  ...CONTRACT,
  contract_parties: [
    {
      id: 1,
      contract_id: 7,
      client_id: 31,
      role: 'PRINCIPAL',
      role_label: '委托人',
      client_detail: { id: 31, name: '某某塑料制品厂', is_our_client: true },
    },
  ],
} as unknown as ContractListItem

/** 客户库里搜到的一条（`/client/parties/search`） */
const PARTY_HIT = { id: 42, name: '某某灯饰配件有限公司', is_our_client: false }

function renderPage(path = '/projects/7/edit') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/projects/:id/edit" element={<ProjectEditPage />} />
          <Route path="/projects" element={<div>PROJECT_LIST</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

/** 输入关键词并等到客户库检索真的发出去（250ms 防抖，用真计时器等它） */
async function searchAndWait(keyword: string) {
  fireEvent.change(screen.getByLabelText('搜索当事人'), { target: { value: keyword } })
  await waitFor(() => expect(api.searchPartyClients).toHaveBeenCalledWith(keyword, expect.anything()), {
    timeout: 2000,
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  // 企业数据源会被记住（localStorage）：清掉，保证每条用例的默认值都是企查查
  localStorage.clear()
  api.getContract.mockResolvedValue(CONTRACT)
  api.updateContract.mockImplementation(async (_id: number, payload: object) => ({
    ...CONTRACT,
    ...payload,
  }))
  api.searchPartyClients.mockResolvedValue([])
  api.searchPartyCompanies.mockResolvedValue([])
  api.prefillPartyCompany.mockResolvedValue({ provider: 'tianyancha', prefill: {}, existing_client: null })
  api.recognizeIdentityDoc.mockResolvedValue({
    success: true,
    doc_type: 'id_card',
    extracted_data: {},
    confidence: 0,
    error: null,
    raw_text: '',
  })
  api.addContractParty.mockResolvedValue({})
  api.removeContractParty.mockResolvedValue(undefined)
  api.createPartyClient.mockResolvedValue({ id: 88, name: '新客户' })
  conflict.checkConflicts.mockResolvedValue({
    verdict: 'none',
    advice: '',
    total: 0,
    hits: [],
    degraded_reason: null,
  })
  conflict.startOaLogin.mockResolvedValue({ state: 'running', message: '已弹出 OA 登录窗口，请扫码', updated_at: 1 })
  conflict.getOaLoginStatus.mockResolvedValue({ state: 'running', message: '等待扫码', updated_at: 2 })
})

describe('ProjectEditPage · 基本渲染', () => {
  it('把合同现有值填进表单（收费标签回填成代码对应的选项）', async () => {
    renderPage()
    const name = (await screen.findByDisplayValue(CONTRACT.name)) as HTMLInputElement
    expect(name.value).toBe(CONTRACT.name)
    // 固定收费 → FIXED 选项被选中
    const fee = screen.getByLabelText('收费方式') as HTMLSelectElement
    expect(fee.value).toBe('FIXED')
    // 中文标签「一审」回填成代码 first_trial 的勾选状态
    expect((screen.getByLabelText('一审') as HTMLInputElement).checked).toBe(true)
  })

  it('没有改动时保存不可点（避免发空 PUT）', async () => {
    renderPage()
    const save = await screen.findByRole('button', { name: '保存' })
    expect((save as HTMLButtonElement).disabled).toBe(true)
  })

  it('非法 id 重定向回项目列表', async () => {
    renderPage('/projects/abc/edit')
    expect(await screen.findByText('PROJECT_LIST')).toBeTruthy()
    expect(api.getContract).not.toHaveBeenCalled()
  })
})

describe('ProjectEditPage · 保存', () => {
  it('只提交改过的字段，并按 new 值刷新缓存后回详情页', async () => {
    renderPage()
    const name = (await screen.findByDisplayValue(CONTRACT.name)) as HTMLInputElement
    fireEvent.change(name, { target: { value: '新名字' } })
    fireEvent.click(screen.getByRole('button', { name: '保存' }))

    await waitFor(() => expect(api.updateContract).toHaveBeenCalledTimes(1))
    expect(api.updateContract).toHaveBeenCalledWith(7, { name: '新名字' }, { confirmFinance: false })
    await waitFor(() => expect(nav.navigate).toHaveBeenCalledWith('/projects/7', { replace: true }))
    expect(toastMock.success).toHaveBeenCalledWith('已保存')
  })

  it('校验不通过时不发请求（清空名称 → 报错）', async () => {
    renderPage()
    const name = (await screen.findByDisplayValue(CONTRACT.name)) as HTMLInputElement
    fireEvent.change(name, { target: { value: '  ' } })
    fireEvent.click(screen.getByRole('button', { name: '保存' }))

    expect(await screen.findByText('名称不能为空')).toBeTruthy()
    expect(api.updateContract).not.toHaveBeenCalled()
  })

  it('改收费先弹二次确认，确认后带 confirm_finance', async () => {
    renderPage()
    const amount = (await screen.findByDisplayValue('50000.00')) as HTMLInputElement
    fireEvent.change(amount, { target: { value: '60000' } })
    fireEvent.click(screen.getByRole('button', { name: '保存' }))

    // 还没发请求：先让人看清楚代价
    expect(await screen.findByText('确认修改收费？')).toBeTruthy()
    expect(api.updateContract).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: '确认保存' }))
    await waitFor(() =>
      expect(api.updateContract).toHaveBeenCalledWith(7, { fixed_amount: 60000 }, { confirmFinance: true }),
    )
  })

  it('保存失败：后端文案原样展示，且停在编辑页不清空输入', async () => {
    api.updateContract.mockRejectedValueOnce(new Error('关键财务操作需二次确认'))
    renderPage()
    const amount = (await screen.findByDisplayValue('50000.00')) as HTMLInputElement
    fireEvent.change(amount, { target: { value: '60000' } })
    fireEvent.click(screen.getByRole('button', { name: '保存' }))
    fireEvent.click(await screen.findByRole('button', { name: '确认保存' }))

    await waitFor(() => expect(toastMock.error).toHaveBeenCalled())
    expect(nav.navigate).not.toHaveBeenCalled()
    expect((screen.getByDisplayValue('60000') as HTMLInputElement).value).toBe('60000')
  })
})


describe('ProjectEditPage · 当事人（即时生效）', () => {
  it('库里搜到 → 选中即挂到项目上（不经过「保存」按钮）', async () => {
    api.searchPartyClients.mockResolvedValue([PARTY_HIT])
    renderPage()
    await screen.findByDisplayValue(CONTRACT.name)

    await searchAndWait('某某灯饰')
    // 身份选项在下拉脚注里（默认「委托人」），这里挂的是对方当事人
    fireEvent.change(screen.getByLabelText('新当事人身份'), { target: { value: 'OPPOSING' } })

    fireEvent.click(await screen.findByRole('option', { name: /某某灯饰配件有限公司/ }))
    await waitFor(() => expect(api.addContractParty).toHaveBeenCalledWith(7, PARTY_HIT.id, 'OPPOSING'))
    expect(api.updateContract).not.toHaveBeenCalled()
    // 挂完立刻回读这份合同：详情页/编辑页共用同一个缓存键
    await waitFor(() => expect(api.getContract).toHaveBeenCalledTimes(2))
  })

  it('库里没有的法人 → 查企业 → 用预填资料建档并挂上（带上法定代表人）', async () => {
    api.searchPartyClients.mockResolvedValue([])
    api.searchPartyCompanies.mockResolvedValue([
      {
        company_id: 'c-1',
        company_name: '某某塑料制品厂',
        legal_person: '陈某某',
        status: '存续',
        establish_date: '',
        registered_capital: '',
        phone: '',
      },
    ])
    api.prefillPartyCompany.mockResolvedValue({
      provider: 'tianyancha',
      prefill: {
        client_type: 'legal',
        name: '某某塑料制品厂',
        id_number: '91440600MA0000001X',
        legal_representative: '陈某某',
        address: '佛山市某某区某某路 1 号',
        phone: '',
      },
      existing_client: null,
    })
    api.createPartyClient.mockResolvedValue({ id: 88, name: '某某塑料制品厂' })
    renderPage()
    await screen.findByDisplayValue(CONTRACT.name)

    await searchAndWait('某某塑料制品厂')
    fireEvent.click(await screen.findByRole('button', { name: /查企业/ }))
    fireEvent.click(await screen.findByRole('button', { name: /某某塑料制品厂/ }))
    fireEvent.click(await screen.findByRole('button', { name: '建档并添加' }))

    await waitFor(() =>
      expect(api.createPartyClient).toHaveBeenCalledWith({
        name: '某某塑料制品厂',
        clientType: 'legal',
        isOurClient: true,
        legalRepresentative: '陈某某',
        idNumber: '91440600MA0000001X',
        address: '佛山市某某区某某路 1 号',
        phone: '',
      }),
    )
    await waitFor(() => expect(api.addContractParty).toHaveBeenCalledWith(7, 88, 'PRINCIPAL'))
    // 数据源一次只查一个：默认企查查（天眼查 MCP 端点当前 404）
    expect(api.searchPartyCompanies).toHaveBeenCalledWith('某某塑料制品厂', { provider: 'qichacha' })
    expect(api.prefillPartyCompany).toHaveBeenCalledWith('c-1', { provider: 'qichacha' })
  })

  it('查到的企业客户库里已有 → 直接挂接，不重复建档', async () => {
    api.searchPartyClients.mockResolvedValue([])
    api.searchPartyCompanies.mockResolvedValue([
      {
        company_id: 'c-2',
        company_name: '某某灯饰配件有限公司',
        legal_person: '梁某某',
        status: '存续',
        establish_date: '',
        registered_capital: '',
        phone: '',
      },
    ])
    api.prefillPartyCompany.mockResolvedValue({
      provider: 'qichacha',
      prefill: {
        client_type: 'legal',
        name: '某某灯饰配件有限公司',
        id_number: '91440700MA0000002Y',
        legal_representative: '梁某某',
        address: '',
        phone: '',
      },
      existing_client: { id: 31, name: '某某灯饰配件有限公司' },
    })
    renderPage()
    await screen.findByDisplayValue(CONTRACT.name)

    await searchAndWait('某某灯饰')
    fireEvent.change(screen.getByLabelText('新当事人身份'), { target: { value: 'OPPOSING' } })
    fireEvent.click(await screen.findByRole('button', { name: /查企业/ }))
    fireEvent.click(await screen.findByRole('button', { name: /某某灯饰配件有限公司/ }))
    fireEvent.click(await screen.findByRole('button', { name: '挂到本项目' }))

    await waitFor(() => expect(api.addContractParty).toHaveBeenCalledWith(7, 31, 'OPPOSING'))
    expect(api.createPartyClient).not.toHaveBeenCalled()
  })

  it('数据源可切换：换成天眼查就只用天眼查查', async () => {
    api.searchPartyClients.mockResolvedValue([])
    renderPage()
    await screen.findByDisplayValue(CONTRACT.name)

    await searchAndWait('某某塑料')
    fireEvent.click(await screen.findByRole('button', { name: /查企业/ }))
    await waitFor(() => expect(api.searchPartyCompanies).toHaveBeenCalledWith('某某塑料', { provider: 'qichacha' }))

    fireEvent.change(screen.getByLabelText('企业数据源'), { target: { value: 'tianyancha' } })
    await waitFor(() => expect(api.searchPartyCompanies).toHaveBeenCalledWith('某某塑料', { provider: 'tianyancha' }))
  })

  it('手动建档：法人不填法定代表人不能提交（后端 400 的前置拦截）', async () => {
    api.searchPartyClients.mockResolvedValue([])
    renderPage()
    await screen.findByDisplayValue(CONTRACT.name)

    await searchAndWait('某某塑料制品厂')
    fireEvent.click(await screen.findByRole('button', { name: '新增当事人' }))

    // 名字像法人 → 类型默认「法人」（按钮组里 aria-pressed）→ 法定代表人空着时按钮必须禁用
    expect(screen.getByRole('button', { name: '法人' }).getAttribute('aria-pressed')).toBe('true')
    const submit = (await screen.findByRole('button', { name: '建档并添加' })) as HTMLButtonElement
    expect(submit.disabled).toBe(true)

    fireEvent.change(screen.getByLabelText('法定代表人'), { target: { value: '陈某某' } })
    await waitFor(() => expect((screen.getByRole('button', { name: '建档并添加' }) as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(screen.getByRole('button', { name: '建档并添加' }))

    await waitFor(() =>
      expect(api.createPartyClient).toHaveBeenCalledWith({
        name: '某某塑料制品厂',
        clientType: 'legal',
        isOurClient: true,
        legalRepresentative: '陈某某',
      }),
    )
  })

  it('贴一张身份证照片 → 自动预填姓名/证件号/地址（识别只做预填）', async () => {
    api.searchPartyClients.mockResolvedValue([])
    api.recognizeIdentityDoc.mockResolvedValue({
      success: true,
      doc_type: 'id_card',
      confidence: 0.92,
      extracted_data: { name: '张三', id_number: '440101199001011234', address: '广州市天河区某路 1 号' },
      error: null,
      raw_text: '',
    })
    renderPage()
    await screen.findByDisplayValue(CONTRACT.name)

    await searchAndWait('张三')
    fireEvent.click(await screen.findByRole('button', { name: '新增当事人' }))

    const file = new File([new Uint8Array([1, 2, 3])], 'id-card.png', { type: 'image/png' })
    fireEvent.change(screen.getByLabelText('选择证件图片'), { target: { files: [file] } })

    await waitFor(() => expect(api.recognizeIdentityDoc).toHaveBeenCalled())
    await waitFor(() => expect((screen.getByLabelText('当事人名称') as HTMLInputElement).value).toBe('张三'))
    // 自然人只问身份证号 / 住址，不给「法定代表人」
    expect((screen.getByLabelText('身份证号') as HTMLInputElement).value).toBe('440101199001011234')
    expect((screen.getByLabelText('住址') as HTMLInputElement).value).toBe('广州市天河区某路 1 号')
    expect(screen.queryByLabelText('法定代表人')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: '建档并添加' }))
    await waitFor(() =>
      expect(api.createPartyClient).toHaveBeenCalledWith({
        name: '张三',
        clientType: 'natural',
        isOurClient: true,
        idNumber: '440101199001011234',
        address: '广州市天河区某路 1 号',
      }),
    )
  })

  it('非法人组织：法定代表人不是必填（后端只对「法人」强制）', async () => {
    api.searchPartyClients.mockResolvedValue([])
    renderPage()
    await screen.findByDisplayValue(CONTRACT.name)

    await searchAndWait('某某合伙')
    fireEvent.click(await screen.findByRole('button', { name: '新增当事人' }))

    fireEvent.click(screen.getByRole('button', { name: '非法人组织' }))
    fireEvent.change(screen.getByLabelText('当事人名称'), { target: { value: '广州某某合伙企业（有限合伙）' } })
    fireEvent.click(screen.getByRole('button', { name: '建档并添加' }))

    await waitFor(() =>
      expect(api.createPartyClient).toHaveBeenCalledWith({
        name: '广州某某合伙企业（有限合伙）',
        clientType: 'non_legal_org',
        isOurClient: true,
      }),
    )
  })

  it('移除当事人 → 只发删除请求，客户档案不动', async () => {
    api.getContract.mockResolvedValue(CONTRACT_WITH_PARTIES)
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: '移除当事人 某某塑料制品厂' }))

    await waitFor(() => expect(api.removeContractParty).toHaveBeenCalledWith(7, 31))
    expect(api.updateContract).not.toHaveBeenCalled()
  })

  it('改身份 → 走同一条 upsert（POST 同一条当事人即改 role）', async () => {
    api.getContract.mockResolvedValue(CONTRACT_WITH_PARTIES)
    renderPage()
    fireEvent.change(await screen.findByLabelText('某某塑料制品厂 的身份'), {
      target: { value: 'BENEFICIARY' },
    })

    await waitFor(() => expect(api.addContractParty).toHaveBeenCalledWith(7, 31, 'BENEFICIARY'))
  })

  it('检索框里按回车只选候选，绝不把整个项目表单提交出去', async () => {
    api.searchPartyClients.mockResolvedValue([PARTY_HIT])
    renderPage()
    // 先造一个「有改动」的状态：否则保存本来就不会发请求，测不出回车有没有误提交
    const name = (await screen.findByDisplayValue(CONTRACT.name)) as HTMLInputElement
    fireEvent.change(name, { target: { value: '新名字' } })

    await searchAndWait('某某灯饰')
    await screen.findByRole('option', { name: /某某灯饰配件有限公司/ })
    fireEvent.keyDown(screen.getByLabelText('搜索当事人'), { key: 'Enter' })

    await waitFor(() => expect(api.addContractParty).toHaveBeenCalled())
    expect(api.updateContract).not.toHaveBeenCalled()
  })
})

describe('ProjectEditPage · 利冲预查', () => {
  it('打开页面不查已存在的当事人（存量早就在立项时查过，编辑页不再刷一遍）', async () => {
    api.getContract.mockResolvedValue(CONTRACT_WITH_PARTIES)
    renderPage()
    await screen.findByDisplayValue(CONTRACT.name)

    // 等过防抖窗口，确认一个利冲请求都没发、行上也没有徽标
    await new Promise((r) => setTimeout(r, 900))
    expect(conflict.checkConflicts).not.toHaveBeenCalled()
    expect(screen.queryByText('无冲突')).toBeNull()
    expect(screen.queryByText('没查成')).toBeNull()
  })

  it('新挂的对方当事人命中在办案件 → 红色提示（预查只提示、不阻断）', async () => {
    api.searchPartyClients.mockResolvedValue([PARTY_HIT])
    conflict.checkConflicts.mockResolvedValue({
      verdict: 'block',
      advice: '不能立项：先走利冲审批，审批通过前不要接触对方当事人。',
      total: 2,
      hits: [],
      degraded_reason: null,
    })
    renderPage()
    await screen.findByDisplayValue(CONTRACT.name)

    fireEvent.change(screen.getByLabelText('搜索当事人'), { target: { value: '某某灯饰' } })
    await screen.findByRole('option', { name: /某某灯饰配件有限公司/ })
    fireEvent.change(screen.getByLabelText('新当事人身份'), { target: { value: 'OPPOSING' } })
    fireEvent.click(screen.getByRole('option', { name: /某某灯饰配件有限公司/ }))

    await waitFor(() =>
      expect(conflict.checkConflicts).toHaveBeenCalledWith({
        names: [PARTY_HIT.name],
        side: 'OPPOSING',
        contract_id: 7,
      }),
    )
    await waitFor(() =>
      expect(toastMock.error).toHaveBeenCalledWith(expect.stringContaining('利冲预查'), expect.anything()),
    )
  })
})

describe('ProjectEditPage · 利冲没查成时的文案', () => {
  it('后端降级原因里的异常码不会甩给律师', async () => {
    api.searchPartyClients.mockResolvedValue([PARTY_HIT])
    conflict.checkConflicts.mockResolvedValue({
      verdict: 'unknown',
      advice: '没查成：…',
      total: 0,
      hits: [],
      degraded_reason: 'JTN_OA_COOKIE_MISSING: OA 登录态已失效，请重新扫码登录后再查利冲',
    })
    renderPage()
    await screen.findByDisplayValue(CONTRACT.name)

    await searchAndWait('某某灯饰')
    fireEvent.click(await screen.findByRole('option', { name: /某某灯饰配件有限公司/ }))

    await waitFor(() => expect(toastMock.warning).toHaveBeenCalled())
    const msg = toastMock.warning.mock.calls.at(-1)![0] as string
    expect(msg).toContain('OA 登录态已失效')
    expect(msg).not.toContain('JTN_OA_COOKIE_MISSING')
  })
})

describe('ProjectEditPage · OA 登录态失效时自动弹出扫码窗', () => {
  it('利冲没查成且原因是登录态 → 拉起登录窗口，扫完自动重查', async () => {
    api.searchPartyClients.mockResolvedValue([PARTY_HIT])
    conflict.checkConflicts.mockResolvedValue({
      verdict: 'unknown',
      advice: '',
      total: 0,
      hits: [],
      degraded_reason: 'JTN_OA_COOKIE_MISSING: OA 登录态已失效，请重新扫码登录后再查利冲',
    })
    conflict.getOaLoginStatus.mockResolvedValue({
      state: 'success',
      message: '登录成功（7 个 cookie），可以重查利冲了',
      updated_at: 3,
    })
    renderPage()
    await screen.findByDisplayValue(CONTRACT.name)

    await searchAndWait('某某灯饰')
    fireEvent.click(await screen.findByRole('option', { name: /某某灯饰配件有限公司/ }))

    // 弹窗出现 → 后端被要求拉起扫码窗口
    expect(await screen.findByText('登录律所 OA')).toBeTruthy()
    await waitFor(() => expect(conflict.startOaLogin).toHaveBeenCalledTimes(1))

    // 轮询到 success → 自动重查刚才那个人（checkConflicts 第二次），弹窗收起
    await waitFor(() => expect(conflict.checkConflicts).toHaveBeenCalledTimes(2), { timeout: 5000 })
    await waitFor(() => expect(screen.queryByText('登录律所 OA')).toBeNull())
  })
})

describe('ProjectEditPage · 新增法人并指定身份', () => {
  it('弹窗里选「对方当事人」→ 按 OPPOSING 建档，电话/法代身份证号一并写入', async () => {
    api.searchPartyClients.mockResolvedValue([])
    api.createPartyClient.mockResolvedValue({ id: 88, name: '某某科技有限责任公司' })
    renderPage()
    await screen.findByDisplayValue(CONTRACT.name)

    fireEvent.click(await screen.findByRole('button', { name: '新增当事人' }))
    fireEvent.click(screen.getByRole('button', { name: '法人' }))
    fireEvent.change(screen.getByLabelText('当事人名称'), { target: { value: '某某科技有限责任公司' } })
    fireEvent.change(screen.getByLabelText('统一社会信用代码'), { target: { value: '91440600MA0000001X' } })
    fireEvent.change(screen.getByLabelText('法定代表人'), { target: { value: '陈某某' } })
    fireEvent.change(screen.getByLabelText('法定代表人身份证号'), { target: { value: '440101199001011234' } })
    fireEvent.change(screen.getByLabelText('联系电话'), { target: { value: '138****0000' } })
    fireEvent.click(screen.getByRole('button', { name: '对方当事人' }))
    fireEvent.click(screen.getByRole('button', { name: '建档并添加' }))

    await waitFor(() =>
      expect(api.createPartyClient).toHaveBeenCalledWith({
        name: '某某科技有限责任公司',
        clientType: 'legal',
        isOurClient: false,
        legalRepresentative: '陈某某',
        legalRepresentativeIdNumber: '440101199001011234',
        idNumber: '91440600MA0000001X',
        phone: '138****0000',
      }),
    )
    await waitFor(() => expect(api.addContractParty).toHaveBeenCalledWith(7, 88, 'OPPOSING'))
  })

  it('自然人没有「法定代表人 / 法代身份证号」两栏', async () => {
    api.searchPartyClients.mockResolvedValue([])
    renderPage()
    await screen.findByDisplayValue(CONTRACT.name)

    fireEvent.click(await screen.findByRole('button', { name: '新增当事人' }))
    // 默认就是自然人（名字为空时猜自然人）
    expect(screen.queryByLabelText('法定代表人')).toBeNull()
    expect(screen.queryByLabelText('法定代表人身份证号')).toBeNull()
    // 切到法人后两栏才出现
    fireEvent.click(screen.getByRole('button', { name: '法人' }))
    expect(screen.getByLabelText('法定代表人')).toBeTruthy()
    expect(screen.getByLabelText('法定代表人身份证号')).toBeTruthy()
  })
})
