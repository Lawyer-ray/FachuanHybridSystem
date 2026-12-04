// @vitest-environment jsdom
/**
 * 当事人 360 页面单测（jsdom + 真实 timers）。
 *
 * mock 边界：`../api` 里会发请求的详情/关联/历史/改档/归档函数；`clientApi` 与类型
 * 保持真实导出。覆盖三件会直接影响律师判断的事：
 * 1. 读态能看见人是谁、关联 tab 各有多少条；
 * 2. 改档只提交改动字段（后端 exclude_unset，多传会变成显式清空）；
 * 3. 有关联时删除按钮必须是 disabled，且 title 说清被什么挡住。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('sonner', () => ({
  toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() },
}))

/**
 * 利冲预查**走真实 hook**：后端登录态失效时返回的是 200 + `verdict: unknown`，
 * 不是抛错（见 contracts/api/conflict_api.py 的降级结构）。这里就用这个真实形状
 * 把「扫码按钮出不出来」钉死——上一版只在 catch 里判，结果线上一个按钮都没有。
 */
const degradedConflict = vi.hoisted(() => ({
  verdict: 'unknown',
  advice:
    '没查成：JTN_OA_COOKIE_MISSING: OA 登录态已失效，请重新扫码登录后再查利冲。这不等于没有冲突，请到 OA「案件预检」手动检索一次。',
  total: 0,
  hits: [],
  degraded_reason: 'JTN_OA_COOKIE_MISSING: OA 登录态已失效，请重新扫码登录后再查利冲',
}))

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  const json = async () => degradedConflict
  return {
    ...actual,
    createApiClient: () => ({ post: () => ({ json }), get: () => ({ json }) }),
  }
})

vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api')>()
  return {
    ...actual,
    getParty: vi.fn(),
    getPartyRelations: vi.fn(),
    getPartyHistory: vi.fn(),
    updateParty: vi.fn(),
    archiveParty: vi.fn(),
    unarchiveParty: vi.fn(),
  }
})

import {
  archiveParty,
  getParty,
  getPartyHistory,
  getPartyRelations,
  unarchiveParty,
  updateParty,
} from '../api'
import type { PartyDetail, PartyRelations } from '../types'
import { PartyDetailPage } from './PartyDetailPage'

const PARTY: PartyDetail = {
  id: 7,
  name: '张某',
  phone: '13800138000', // privacy-allow
  address: '佛山市南海区桂城街道',
  client_type: 'natural',
  client_type_label: '自然人',
  id_number: '440600199001011233',
  legal_representative: '',
  legal_representative_id_number: '',
  is_our_client: true,
  identity_docs: [
    {
      id: 1,
      doc_type: 'id_card',
      doc_type_label: '身份证',
      file_path: '/media/id-card.jpg',
      expiry_date: '2030-01-01',
      uploaded_at: '2026-01-01T00:00:00Z',
    },
  ],
  identity_doc_status: 'complete',
  case_count: 2,
  contract_count: 1,
  archived_at: null,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}

const RELATIONS: PartyRelations = {
  cases: [
    { id: 11, contract_id: 21, name: '张某诉某公司劳动争议', case_type: '劳动争议', status: '在办', legal_status: '原告' },
    { id: 12, contract_id: 21, name: '某银行诉张某金融借款合同纠纷', case_type: '金融借款', status: '已结案', legal_status: '被告' },
  ],
  contracts: [
    { id: 21, name: '张某委托代理合同', case_type: '民事', status: '在办', role: '委托人' },
  ],
  supplementary_agreements: [],
  gsxt_tasks: [],
  property_clues: [{ id: 31, name: '某银行账户' }],
  deletable: false,
  blockers: [
    { kind: 'case', label: '案件', count: 2 },
    { kind: 'contract', label: '合同', count: 1 },
  ],
}

const getPartyMock = vi.mocked(getParty)
const relationsMock = vi.mocked(getPartyRelations)
const historyMock = vi.mocked(getPartyHistory)
const updateMock = vi.mocked(updateParty)
const archiveMock = vi.mocked(archiveParty)
const unarchiveMock = vi.mocked(unarchiveParty)

function setup(path = '/parties/7') {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/parties" element={<div>parties-list</div>} />
          <Route path="/parties/:id" element={<PartyDetailPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  getPartyMock.mockResolvedValue(PARTY)
  relationsMock.mockResolvedValue(RELATIONS)
  historyMock.mockResolvedValue({ items: [], total: 0 })
  updateMock.mockImplementation(async (_id, patch) => ({ ...PARTY, ...patch }) as PartyDetail)
  archiveMock.mockResolvedValue(undefined)
  unarchiveMock.mockResolvedValue(undefined)
})

describe('PartyDetailPage', () => {
  it('读态渲染姓名与关联 tab 计数', async () => {
    setup()
    expect(await screen.findByRole('heading', { level: 1, name: '张某' })).toBeTruthy()

    // 项目与子项目合并成一个 tab：不再有独立的「子项目」tab
    expect(screen.queryByRole('tab', { name: /子项目/ })).toBeNull()
    expect(within(screen.getByRole('tab', { name: /^项目/ })).getByText('1')).toBeTruthy()
    // 子项目以缩进行出现在项目下面，并且带计数摘要
    expect(await screen.findByText('张某诉某公司劳动争议')).toBeTruthy()
    expect(screen.getByText('1 个项目')).toBeTruthy()
    expect(screen.getByText('2 个子项目')).toBeTruthy()
    expect(within(screen.getByRole('tab', { name: /^证件/ })).getByText('1')).toBeTruthy()
    expect(within(screen.getByRole('tab', { name: /财产线索/ })).getByText('1')).toBeTruthy()
  })

  it('点「编辑」改电话后保存：updateParty 只收到 {phone}', async () => {
    setup()
    await screen.findByRole('heading', { level: 1, name: '张某' })

    fireEvent.click(screen.getByRole('button', { name: '编辑' }))
    const phone = await screen.findByDisplayValue('13800138000') // privacy-allow
    fireEvent.change(phone, { target: { value: '13900139000' } }) // privacy-allow
    fireEvent.click(screen.getByRole('button', { name: '保存' }))

    await waitFor(() => expect(updateMock).toHaveBeenCalledTimes(1))
    expect(updateMock).toHaveBeenCalledWith(7, { phone: '13900139000' }) // privacy-allow
  })

  it('登录态失效（200 + unknown）：结果里必须出现「扫码登录 OA」按钮', async () => {
    setup()
    await screen.findByRole('heading', { level: 1, name: '张某' })

    fireEvent.click(screen.getByRole('button', { name: '利冲检查' }))

    expect(await screen.findByRole('button', { name: /扫码登录 OA/ })).toBeTruthy()
    // 内部错误码不能原样丢给律师
    expect(screen.queryByText(/JTN_OA_COOKIE_MISSING/)).toBeNull()
  })

  it('deletable:false 时删除按钮 disabled，title 列出 blockers', async () => {
    setup()
    const remove = await screen.findByRole('button', { name: '删除' })

    expect((remove as HTMLButtonElement).disabled).toBe(true)
    // blockers 的中文名走前端统一词表：后端说「合同/案件」，界面说「项目/子项目」
    expect(remove.getAttribute('title')).toContain('子项目 2')
    expect(remove.getAttribute('title')).toContain('项目 1')
  })
})
