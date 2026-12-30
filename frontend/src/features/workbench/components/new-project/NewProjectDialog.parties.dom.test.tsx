// @vitest-environment jsdom
/**
 * 新建项目：多当事人文书（判决书图片 / 扫描 PDF）识别 → 可编辑预览 → 手选我方/对方 →
 * 确认进名册 → 创建时 parties 带透传字段。
 *
 * 也钉住路由：图片直接走 `onAnalyzeParties`（合同解析 0 次）；PDF 合同解析失败时回退
 * `onAnalyzeParties`，两者都失败才显示原错误。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { EnrichPartiesResult } from '@/lib/enterprise-lookup'
import type { IntakeAnalyzeResult, IntakePartyAnalyzeResult } from '../../api/intake'

const api = vi.hoisted(() => ({
  listCauseDictionary: vi.fn(),
  searchClientSuggestions: vi.fn(),
  searchCauseSuggestions: vi.fn(),
  analyzeContract: vi.fn(),
  analyzeParties: vi.fn(),
  enrich: vi.fn(),
  onSubmit: vi.fn(),
}))

vi.mock('../../api/project-name', () => ({
  listCauseDictionary: api.listCauseDictionary,
  searchClientSuggestions: api.searchClientSuggestions,
  searchCauseSuggestions: api.searchCauseSuggestions,
}))
vi.mock('../../api/conflict', () => ({
  startOaLogin: vi.fn().mockResolvedValue({ state: 'running', message: '', updated_at: 0 }),
  getOaLoginStatus: vi.fn().mockResolvedValue({ state: 'running', message: '', updated_at: 0 }),
}))

import { NewProjectDialog } from './NewProjectDialog'

function wrap(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}

const party = (over: Record<string, unknown> = {}) => ({
  name: '某甲公司',
  raw_status: '原告',
  legal_status: 'plaintiff',
  orig_legal_status: '',
  kind: 'legal',
  credit_code: '',
  address: '',
  legal_representative: '',
  agents: [],
  suggested_side: 'principal',
  source_quote: '',
  confidence: 0.8,
  match_kind: 'none',
  client_id: null,
  client_label: '',
  ...over,
})

const PARTIES_RESULT: IntakePartyAnalyzeResult = {
  verdict: {
    document_kind: 'judgment',
    court_name: '',
    case_number: '',
    case_type_hint: '',
    trial_level_hint: '',
    parties: [
      party({ name: '某甲公司' }),
      party({ name: '某乙公司', raw_status: '被告', legal_status: 'defendant', suggested_side: 'opposing' }),
    ] as never,
    warnings: [],
  },
  document: {
    filename: '判决书.png',
    extraction_method: 'ocr',
    char_count: 100,
    review_flags: [],
    analyzed_at: '',
  },
  warnings: [],
  model: '测试模型',
}

const ENRICH_RESULT: EnrichPartiesResult = {
  provider: '企查查',
  total: 2,
  items: [
    {
      name: '某甲公司',
      entity_type: 'legal',
      outcome: 'matched_existing',
      matched: false,
      reason: '',
      matched_existing: true,
      match_kind: 'exact_name',
      client_id: 21,
      client_label: '某甲公司',
      existing: null,
      provider: '',
      company_id: '',
      company_name: '',
      credit_code: '',
      address: '',
      legal_representative: '',
      enterprise_type: '',
      status: '',
      prefill: null,
      candidates: [],
      source_indexes: [0],
    },
    {
      name: '某乙公司',
      entity_type: 'legal',
      outcome: 'enriched',
      matched: true,
      reason: '',
      matched_existing: false,
      match_kind: '',
      client_id: null,
      client_label: '',
      existing: null,
      provider: '企查查',
      company_id: 'c1',
      company_name: '某乙公司',
      credit_code: 'TESTCODE0001',
      address: '测试地址 1 号',
      legal_representative: '测试代表人',
      enterprise_type: '',
      status: '',
      prefill: null,
      candidates: [],
      source_indexes: [1],
    },
  ],
}

function imageFile(name = '判决书.png') {
  return new File(['x'], name, { type: 'image/png' })
}
function pdfFile() {
  return new File(['x'], '扫描判决书.pdf', { type: 'application/pdf' })
}

function fileInput(): HTMLInputElement {
  const input = document.querySelector('input[type=file]')
  if (!(input instanceof HTMLInputElement)) throw new Error('对话框里没有文件选择框')
  return input
}

beforeEach(() => {
  vi.clearAllMocks()
  api.listCauseDictionary.mockResolvedValue(['买卖合同纠纷'])
  api.searchClientSuggestions.mockResolvedValue([])
  api.searchCauseSuggestions.mockResolvedValue([])
  api.onSubmit.mockResolvedValue(undefined)
  api.analyzeContract.mockResolvedValue({} as IntakeAnalyzeResult)
  api.analyzeParties.mockResolvedValue(PARTIES_RESULT)
  api.enrich.mockResolvedValue(ENRICH_RESULT)
})

function renderDialog() {
  return wrap(
    <NewProjectDialog
      open
      onOpenChange={vi.fn()}
      onSubmit={api.onSubmit}
      onAnalyzeContract={api.analyzeContract}
      onAnalyzeParties={api.analyzeParties}
      onEnrichParties={api.enrich}
    />,
  )
}

describe('新建项目：多当事人文书识别', () => {
  it('图片文件只调 analyze-parties（合同解析 0 次）→ 预览出现 → 确认进名册 → 创建带透传字段', async () => {
    renderDialog()
    fireEvent.change(screen.getByLabelText('项目名称'), { target: { value: '判决书立案项目' } })
    fireEvent.change(fileInput(), { target: { files: [imageFile()] } })

    await waitFor(() => expect(api.analyzeParties).toHaveBeenCalledWith(expect.any(File)))
    expect(api.analyzeContract).not.toHaveBeenCalled()
    expect(await screen.findByRole('region', { name: '识别到的当事人' })).toBeTruthy()
    await waitFor(() => expect(api.enrich).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(screen.getByText('已自动补全 · 来源 企查查')).toBeTruthy())

    // 已有档案行带 clientId 的字段灰显；未建档行手选「我方」（原 suggested 是 opposing）
    expect((screen.getByLabelText('某甲公司 证件号') as HTMLInputElement).disabled).toBe(true)
    fireEvent.click(screen.getByLabelText('某乙公司 选我方'))
    fireEvent.click(screen.getByRole('button', { name: /确认加入当事人（2）/ }))

    await waitFor(() => expect(screen.queryByRole('region', { name: '识别到的当事人' })).toBeNull())
    fireEvent.click(screen.getByRole('button', { name: '创建项目' }))
    await waitFor(() => expect(api.onSubmit).toHaveBeenCalledTimes(1))
    const payload = api.onSubmit.mock.calls[0]![0]
    expect(payload.parties).toEqual([
      { name: '某甲公司', clientId: 21, role: 'PRINCIPAL', entityType: 'legal' },
      {
        name: '某乙公司',
        clientId: null,
        role: 'PRINCIPAL',
        entityType: 'legal',
        idNumber: 'TESTCODE0001',
        address: '测试地址 1 号',
        legalRepresentative: '测试代表人',
      },
    ])
  })

  it('取消预览不写入任何当事人', async () => {
    renderDialog()
    fireEvent.change(fileInput(), { target: { files: [imageFile()] } })
    const region = await screen.findByRole('region', { name: '识别到的当事人' })
    fireEvent.click(within(region).getByRole('button', { name: '取消' }))
    await waitFor(() => expect(screen.queryByRole('region', { name: '识别到的当事人' })).toBeNull())
    expect(api.onSubmit).not.toHaveBeenCalled()
  })

  it('PDF 合同解析失败（扫描件）→ 回退 analyze-parties 成功并提示', async () => {
    api.analyzeContract.mockRejectedValue({ data: { message: 'PDF 没有可提取的文字层（疑似扫描件）' } })
    renderDialog()
    fireEvent.change(fileInput(), { target: { files: [pdfFile()] } })

    await waitFor(() => expect(api.analyzeContract).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(api.analyzeParties).toHaveBeenCalledTimes(1))
    expect(await screen.findByText(/扫描件按文书识别了当事人/)).toBeTruthy()
    expect(screen.getByRole('region', { name: '识别到的当事人' })).toBeTruthy()
  })

  it('PDF 两条路都失败 → 显示原合同解析错误', async () => {
    api.analyzeContract.mockRejectedValue({ data: { message: '这份 PDF 没有文字层，扫描件请先 OCR 后再上传' } })
    api.analyzeParties.mockRejectedValue({ data: { message: '分析失败' } })
    renderDialog()
    fireEvent.change(fileInput(), { target: { files: [pdfFile()] } })

    expect(await screen.findByText('这份 PDF 没有文字层，扫描件请先 OCR 后再上传')).toBeTruthy()
    expect(screen.queryByRole('region', { name: '识别到的当事人' })).toBeNull()
  })

  it('accept 含图片扩展名（.jpg/.jpeg/.png）', () => {
    renderDialog()
    const accept = fileInput().getAttribute('accept') ?? ''
    for (const ext of ['.docx', '.pdf', '.txt', '.jpg', '.jpeg', '.png']) {
      expect(accept).toContain(ext)
    }
  })
})
