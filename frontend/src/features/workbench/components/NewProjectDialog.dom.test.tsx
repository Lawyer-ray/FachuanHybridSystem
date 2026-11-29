// @vitest-environment jsdom
/**
 * 新建项目对话框：三个入口的正确性。
 *
 * 钉住本次改动的判据：
 * 1. **不再有「从示例开始」**（示例是原型期的假数据，真要做的是把已有合同/案件导进来）；
 * 2. 「AI 智能导入合同」能把文件喂给解析接口，并把结果当**草稿**用（不直接建库）；
 * 3. 「从 OA 案号导入」按案号查 GUID 后预览；
 * 4. 创建时按来源走对应出口（草稿 / OA / 空白）。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  analyzeContractIntake: vi.fn(),
  lookupOaGuids: vi.fn(),
  previewOaProject: vi.fn(),
  createProjectFromDraft: vi.fn(),
  createProjectFromOa: vi.fn(),
  createBlankProject: vi.fn(),
  currentLawyerId: vi.fn(),
}))
vi.mock('../api/intake', () => ({ analyzeContractIntake: api.analyzeContractIntake }))
vi.mock('../api/oa-link', () => ({ lookupOaGuids: api.lookupOaGuids, previewOaProject: api.previewOaProject }))
vi.mock('../api/project', () => ({
  createProjectFromDraft: api.createProjectFromDraft,
  createProjectFromOa: api.createProjectFromOa,
  createBlankProject: api.createBlankProject,
  currentLawyerId: api.currentLawyerId,
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), loading: vi.fn() } }))

import { NewProjectDialog } from './NewProjectDialog'

function wrap(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <MemoryRouter>
      <QueryClientProvider client={qc}>{ui}</QueryClientProvider>
    </MemoryRouter>,
  )
}

const DRAFT = {
  draft: {
    fields: { name: '某某银行诉某某金融借款合同纠纷', case_type: 'civil', fee_mode: 'FIXED', fixed_amount: 30000 },
    parties: [
      { name: '某某银行', suggested_role: 'PRINCIPAL', client_id: 7, match_kind: 'exact_name', client_label: '某某银行' },
      { name: '谭某某', suggested_role: 'OPPOSING', client_id: null, match_kind: 'none', client_label: '' },
    ],
    lawyers: [],
    needs_review: ['fixed_amount'],
    warnings: [],
    confidence: {},
    source_quotes: {},
    notes: '',
    raw_title: '',
    document_kind: 'contract',
  },
  document: { filename: '委托合同.docx', paragraph_count: 30, table_count: 2, char_count: 4200, truncated: false, analyzed_at: '' },
  warnings: [],
  model: '(平台默认)',
}

beforeEach(() => {
  vi.clearAllMocks()
  api.currentLawyerId.mockResolvedValue(88)
  api.analyzeContractIntake.mockResolvedValue(DRAFT)
  api.createProjectFromDraft.mockResolvedValue({ contractId: 501 })
})

describe('NewProjectDialog', () => {
  it('不再有「从示例开始」，改成了两个导入入口', async () => {
    wrap(<NewProjectDialog open onOpenChange={vi.fn()} />)
    expect(screen.getByText('新建项目')).toBeTruthy()
    expect(screen.queryByText(/从示例开始/)).toBeNull()
    expect(screen.getByText(/AI 智能导入合同/)).toBeTruthy()
    expect(screen.getByText(/从 OA 案号导入/)).toBeTruthy()
  })

  it('喂一份合同 → 解析成草稿 → 创建时走草稿出口（带已匹配到的当事人）', async () => {
    wrap(<NewProjectDialog open onOpenChange={vi.fn()} />)

    const file = new File(['x'], '委托合同.docx', { type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' })
    // 对话框走 Radix Portal，渲染在 document.body 下，不在 render 的 container 里
    const input = document.querySelector('input[type=file]') as HTMLInputElement
    fireEvent.change(input, { target: { files: [file] } })

    await waitFor(() => expect(api.analyzeContractIntake).toHaveBeenCalledWith(file))
    // 解析结果回填到名称输入框（草稿只是「填表」，不写库）
    await waitFor(() => {
      const nameInput = screen.getByLabelText('项目名称') as HTMLInputElement
      expect(nameInput.value).toBe('某某银行诉某某金融借款合同纠纷')
    })
    expect(screen.getByText(/已解析 委托合同\.docx/)).toBeTruthy()
    expect(screen.getByText(/待复核：fixed_amount/)).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: /创建项目/ }))
    await waitFor(() => expect(api.createProjectFromDraft).toHaveBeenCalled())
    expect(api.createBlankProject).not.toHaveBeenCalled()
    expect(api.createProjectFromOa).not.toHaveBeenCalled()
  })

  it('按 OA 案号查一次 → 预览可见 → 创建走 OA 出口', async () => {
    api.lookupOaGuids.mockResolvedValue(['9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d'])
    api.previewOaProject.mockResolvedValue({
      guid: '9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d',
      detail_url: '',
      case_number: '20XXOA0001',
      name: '某某案',
      case_type: 'civil',
      start_date: null,
      case_stage: '',
      representation_stages: [],
      client_side: '',
      responsible_lawyer: '',
      fee_mode: 'FIXED',
      fixed_amount: null,
      fee_currency: 'CNY',
      custom_terms: '',
      clients: [{ name: '某甲方', client_id: 3, client_name: '某甲方', created: false }],
      opponents: [],
      co_parties: [],
      third_parties: [],
      auto_create_allowed: false,
    })
    api.createProjectFromOa.mockResolvedValue({ contractId: 502 })

    wrap(<NewProjectDialog open onOpenChange={vi.fn()} />)
    fireEvent.change(screen.getByPlaceholderText(/律所 OA 案号/), { target: { value: '20XXOA0001' } })
    fireEvent.click(screen.getByRole('button', { name: '查询' }))

    expect(await screen.findByText('某某案')).toBeTruthy()
    expect(api.lookupOaGuids).toHaveBeenCalledWith('20XXOA0001')

    fireEvent.click(screen.getByRole('button', { name: /创建项目/ }))
    await waitFor(() => expect(api.createProjectFromOa).toHaveBeenCalled())
    expect(api.createBlankProject).not.toHaveBeenCalled()
  })
})
