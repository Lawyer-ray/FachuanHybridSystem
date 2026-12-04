// @vitest-environment jsdom
/**
 * 当事人建档弹窗（jsdom）。三条断言各钉一条不许破的口径：
 *
 * ① 「法人」的法定代表人必填标记要跟主体类型一起出现 —— 后端 `ClientIn` 对法人缺
 *    法定代表人直接 400，前端不能等打完一趟才知道那是必填项；
 * ② 提交打 `createParty`，payload 的字段名与取值要和后端对齐：阵营由入口的
 *    `defaultSide` 决定（表单里不给选），空白可选字段不下发（空串会被存成「已填」）；
 * ③ 查重命中只给提示条、列前 3 条并带新窗口的 360 入口，**且不阻断提交** ——
 *    关键词是模糊匹配，误报一次就挡住建档，比偶尔多一条重复记录贵得多。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({ listParties: vi.fn(), createParty: vi.fn() }))
vi.mock('../api', () => ({ ...apiMock }))

// 查企业（企查查 / 天眼查）走 `@/lib/enterprise-lookup`（与项目编辑页共用一份）：
// 不桩掉就会真的去打后端。
const enterprise = vi.hoisted(() => ({ searchCompanies: vi.fn(), prefillCompany: vi.fn() }))
vi.mock('@/lib/enterprise-lookup', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  searchCompanies: enterprise.searchCompanies,
  prefillCompany: enterprise.prefillCompany,
}))

import type { PartyDetail, PartyListItem, PartyListPage } from '../types'
import { PartyCreateDialog } from './PartyCreateDialog'

function emptyPage(): PartyListPage {
  return {
    items: [],
    total: 0,
    page: 1,
    page_size: 20,
    facets: { total: 0, ours: 0, theirs: 0, with_cases: 0, duplicates: 0 },
  }
}

function listItem(over: Partial<PartyListItem> = {}): PartyListItem {
  return {
    id: 7,
    name: '张三',
    phone: '13800000000', // privacy-allow
    client_type: 'natural',
    is_our_client: true,
    id_number: '110101199001011234',
    case_count: 1,
    contract_count: 0,
    identity_doc_status: 'complete',
    duplicate_group: null,
    updated_at: '2026-12-01T10:00:00Z',
    ...over,
  }
}

function detail(over: Partial<PartyDetail> = {}): PartyDetail {
  return {
    id: 21,
    name: '张三',
    phone: '',
    address: '',
    client_type: 'natural',
    client_type_label: '自然人',
    id_number: null,
    legal_representative: '',
    legal_representative_id_number: '',
    is_our_client: true,
    identity_docs: [],
    identity_doc_status: 'none',
    case_count: 0,
    contract_count: 0,
    created_at: '2026-12-19T09:00:00Z',
    updated_at: '2026-12-19T09:00:00Z',
    ...over,
  }
}

function nameInput(): HTMLInputElement {
  return screen.getByPlaceholderText('自然人就写姓名，法人写营业执照全称') as HTMLInputElement
}

/** 主按钮文案在建档中会变（建档 → 建档中…），按 type=submit 取更稳 */
function submitButton(): HTMLButtonElement {
  return document.querySelector('button[type="submit"]') as HTMLButtonElement
}

/**
 * 「标签 + 必填星号」那一格。`PartyFormFields` 把星号渲染进标签同一格，
 * 按整格文本（`法定代表人*`）精确匹配，避免命中「法定代表人 / 负责人证件号」。
 */
function hasRequiredLabel(label: string): boolean {
  return Array.from(document.querySelectorAll('div')).some(
    (el) => el.textContent === `${label}*` && el.lastElementChild?.textContent === '*',
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  apiMock.listParties.mockResolvedValue(emptyPage())
  apiMock.createParty.mockResolvedValue(detail())
  enterprise.searchCompanies.mockResolvedValue([])
  enterprise.prefillCompany.mockResolvedValue({
    provider: 'qichacha',
    prefill: {
      client_type: 'legal',
      name: '某乙贸易有限公司',
      id_number: '91440101MA5CCCCCCC',
      legal_representative: '周某某',
      address: '广州市海珠区某某路 9 号',
      phone: '020-11111111', // privacy-allow：测试夹具（虚构企业/电话）
    },
    existing_client: null,
  })
})

describe('PartyCreateDialog：法人必填法定代表人', () => {
  it('切到「法人」后出现「法定代表人」的必填标记', () => {
    render(<PartyCreateDialog open onOpenChange={vi.fn()} />)
    expect(hasRequiredLabel('法定代表人')).toBe(false)

    fireEvent.click(screen.getByRole('button', { name: '法人' }))

    expect(hasRequiredLabel('法定代表人')).toBe(true)
  })
})

describe('PartyCreateDialog：提交', () => {
  it('打 createParty，阵营取 defaultSide，空白可选字段不下发', async () => {
    const onOpenChange = vi.fn()
    const onCreated = vi.fn()
    render(
      <PartyCreateDialog
        open
        onOpenChange={onOpenChange}
        defaultSide="theirs"
        onCreated={onCreated}
      />,
    )

    fireEvent.change(nameInput(), { target: { value: '  杭州某某科技有限公司 ' } })
    fireEvent.click(screen.getByRole('button', { name: '法人' }))
    fireEvent.change(screen.getByPlaceholderText('18 位统一社会信用代码'), {
      target: { value: '91330100MA2AB1CD2E' },
    })
    fireEvent.change(screen.getByPlaceholderText('后端强制必填'), { target: { value: '李四' } })
    fireEvent.click(submitButton())

    await waitFor(() => expect(apiMock.createParty).toHaveBeenCalledTimes(1))
    expect(apiMock.createParty.mock.calls[0]?.[0]).toEqual({
      name: '杭州某某科技有限公司',
      client_type: 'legal',
      is_our_client: false,
      id_number: '91330100MA2AB1CD2E',
      legal_representative: '李四',
    })
    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false))
    expect(onCreated).toHaveBeenCalledWith(detail())
  })
})

describe('PartyCreateDialog：查企业（企查查 / 天眼查）', () => {
  it('没名称时「查企业」不可点；填了名称后点开候选，选中即把工商档案填进表单', async () => {
    render(<PartyCreateDialog open onOpenChange={vi.fn()} />)

    expect((screen.getByRole('button', { name: /查企业/ }) as HTMLButtonElement).disabled).toBe(true)

    fireEvent.change(nameInput(), { target: { value: '某乙' } })
    expect((screen.getByRole('button', { name: /查企业/ }) as HTMLButtonElement).disabled).toBe(false)

    enterprise.searchCompanies.mockResolvedValue([
      {
        company_id: 'c1',
        company_name: '某乙贸易有限公司',
        legal_person: '周某某',
        status: '在营',
        establish_date: '2015-01-01',
        registered_capital: '100 万',
        phone: '',
      },
    ])
    fireEvent.click(screen.getByRole('button', { name: /查企业/ }))

    fireEvent.click(await screen.findByText('某乙贸易有限公司'))
    fireEvent.click(await screen.findByRole('button', { name: '填入表单' }))

    // 名称、信用代码、法定代表人、地址都进表单，主体类型被钉成法人
    expect(nameInput().value).toBe('某乙贸易有限公司')
    expect((screen.getByPlaceholderText('18 位统一社会信用代码') as HTMLInputElement).value).toBe(
      '91440101MA5CCCCCCC',
    )
    expect((screen.getByPlaceholderText('后端强制必填') as HTMLInputElement).value).toBe('周某某')
  })

  it('库里已有该企业：面板只给「打开已有档案」，不让人再建一条', async () => {
    enterprise.searchCompanies.mockResolvedValue([
      {
        company_id: 'c1',
        company_name: '某乙贸易有限公司',
        legal_person: '周某某',
        status: '在营',
        establish_date: '2015-01-01',
        registered_capital: '100 万',
        phone: '',
      },
    ])
    enterprise.prefillCompany.mockResolvedValue({
      provider: 'qichacha',
      prefill: {
        client_type: 'legal',
        name: '某乙贸易有限公司',
        id_number: '91440101MA5CCCCCCC',
        legal_representative: '周某某',
        address: '',
        phone: '',
      },
      existing_client: { id: 42, name: '某乙贸易有限公司' },
    })
    render(<PartyCreateDialog open onOpenChange={vi.fn()} />)

    fireEvent.change(nameInput(), { target: { value: '某乙' } })
    fireEvent.click(screen.getByRole('button', { name: /查企业/ }))
    fireEvent.click(await screen.findByText('某乙贸易有限公司'))

    const link = await screen.findByRole('link', { name: '打开已有档案' })
    expect(link.getAttribute('href')).toBe('/clients/42')
    expect(screen.queryByRole('button', { name: '填入表单' })).toBeNull()
  })
})

describe('PartyCreateDialog：边输边查重', () => {
  it('命中时出提示条、列前 3 条带 360 入口，且不阻断提交', async () => {
    apiMock.listParties.mockResolvedValue({
      ...emptyPage(),
      total: 4,
      items: [
        listItem({ id: 7, name: '张三' }),
        listItem({ id: 8, name: '张三（分公司）' }),
        listItem({ id: 9, name: '张三三' }),
        listItem({ id: 10, name: '张四' }),
      ],
    })
    const onCreated = vi.fn()
    render(<PartyCreateDialog open onOpenChange={vi.fn()} onCreated={onCreated} />)

    fireEvent.change(nameInput(), { target: { value: '张三' } })

    await waitFor(() => expect(screen.getByText('库中已有疑似同一人')).toBeTruthy(), {
      timeout: 3000,
    })
    // 空筛选 + 关键词 + 第 1 页：查重只借列表接口，不另开端点
    expect(apiMock.listParties.mock.calls[0]?.[0]).toMatchObject({ keyword: '张三', page: 1 })

    // 只列前 3 条，每条都带「查看 360」新窗口入口（新窗口不带走当前填了一半的表单）
    const links = screen.getAllByText('查看 360')
    expect(links).toHaveLength(3)
    expect(links[0]?.getAttribute('href')).toBe('/clients/7')
    expect(links[0]?.getAttribute('target')).toBe('_blank')

    // 不阻断：提示条还在，提交照样打 createParty 并交回新档案
    fireEvent.click(submitButton())
    await waitFor(() => expect(apiMock.createParty).toHaveBeenCalledTimes(1))
    expect(onCreated).toHaveBeenCalledTimes(1)
  })
})
