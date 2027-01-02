// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { TriageJobListResponse } from '../types'
import { TriageCenterCard } from './TriageCenterCard'

const apiMock = vi.hoisted(() => ({
  listTriageJobs: vi.fn(),
  decideTriageJob: vi.fn(),
  triggerTriageExpressTrack: vi.fn(),
  fetchTriagePageBlob: vi.fn(),
  openTriagePdfPreview: vi.fn(),
}))

vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api')>()
  return {
    ...actual,
    listTriageJobs: apiMock.listTriageJobs,
    decideTriageJob: apiMock.decideTriageJob,
    triggerTriageExpressTrack: apiMock.triggerTriageExpressTrack,
    fetchTriagePageBlob: apiMock.fetchTriagePageBlob,
    openTriagePdfPreview: apiMock.openTriagePdfPreview,
  }
})
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

const SAMPLE_RESPONSE: TriageJobListResponse = {
  items: [
    {
      id: 101,
      inbox_message_id: 501,
      part_index: 0,
      filename: '1702_001.pdf',
      page_count: 8,
      intent: 'anomaly_hybrid',
      bucket: 'waiting_human',
      status: 'waiting_human',
      confidence: 0.95,
      is_conflict: true,
      conflict_flags: ['inbound_envelope_with_firm_seal'],
      reason: '入站封皮与我方已盖章冲突',
      reasons: [
        { text: '入站快递封皮（收件为本所）', warn: true },
        { text: '乙方已盖律所章', warn: true },
      ],
      target_kind: 'case',
      case_id: 1,
      contract_id: null,
      target_name: '示例刑事专项代理合同',
      candidates: [],
      folder_path: '',
      dest_paths: [],
      files: [],
      sampled_pages: [
        { page: 1, label: '入站快递封皮' },
        { page: 6, label: '签署页' },
      ],
      tracking_no: '',
      carrier: 'sf',
      follow_ups: [],
      received_label: '12.30',
      created_at: '2026-12-30T10:52:00+08:00',
    },
    {
      id: 102,
      inbox_message_id: 502,
      part_index: 0,
      filename: '1694_001.pdf',
      page_count: 10,
      intent: 'scan_out_mail',
      bucket: 'outbound',
      status: 'waiting_followup',
      confidence: 0.99,
      is_conflict: false,
      conflict_flags: [],
      reason: '顺丰寄出留底联',
      reasons: [{ text: '顺丰寄出联', warn: false }],
      target_kind: 'case',
      case_id: 2,
      contract_id: null,
      target_name: '张某诉某公司合同纠纷',
      candidates: [],
      folder_path: '/tmp/example/3-邮件往来/2026.12.29-邮寄合同给客户',
      dest_paths: ['/tmp/example/3-邮件往来/2026.12.29-邮寄合同给客户/1694_001.pdf'],
      files: ['1694_001.pdf'],
      sampled_pages: [{ page: 1, label: '出站寄件留底' }],
      tracking_no: 'SF1234567890123',
      carrier: 'sf',
      follow_ups: [],
      received_label: '12.29',
      created_at: '2026-12-29T10:36:00+08:00',
    },
  ],
  counts: {
    all: 2,
    waiting_human: 1,
    outbound: 1,
    stamped: 0,
    inbound: 0,
    tracking_active: 1,
  },
}

function renderCard() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <TriageCenterCard />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('TriageCenterCard', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    apiMock.listTriageJobs.mockResolvedValue(SAMPLE_RESPONSE)
    apiMock.decideTriageJob.mockResolvedValue({
      ...SAMPLE_RESPONSE.items[0],
      status: 'done',
      is_conflict: false,
      reason: '已拍板复合执行',
    })
    apiMock.fetchTriagePageBlob.mockResolvedValue(new Blob(['fake-img'], { type: 'image/jpeg' }))
    if (!URL.createObjectURL) {
      URL.createObjectURL = vi.fn(() => 'blob:mock-page')
    } else {
      vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:mock-page')
    }
    if (!URL.revokeObjectURL) {
      URL.revokeObjectURL = vi.fn()
    }
  })

  it('只展示扫描件分流页签（不重复展示发票）并渲染待拍板记录', async () => {
    renderCard()
    await waitFor(() => expect(screen.getByText('1702_001.pdf')).toBeTruthy())
    expect(screen.getByRole('tab', { name: /待拍板/ })).toBeTruthy()
    expect(screen.getByRole('tab', { name: /寄出留痕/ })).toBeTruthy()
    expect(screen.getByRole('tab', { name: /盖章定稿/ })).toBeTruthy()
    expect(screen.getByRole('tab', { name: /收到材料/ })).toBeTruthy()
    expect(screen.queryByRole('tab', { name: /发票/ })).toBeNull()
  })

  it('支持展开拍板并打开 PDF 翻页预览弹窗', async () => {
    renderCard()
    await waitFor(() => expect(screen.getByText('1702_001.pdf')).toBeTruthy())

    // 点击「预览」直接打开 PDF 预览弹窗
    const previewBtns = screen.getAllByRole('button', { name: '预览' })
    expect(previewBtns[0]).toBeTruthy()
    fireEvent.click(previewBtns[0]!)
    expect(await screen.findByRole('dialog', { name: '预览 1702_001.pdf' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '关闭预览' }))

    // 展开 1702 并点击一键拍板
    fireEvent.click(screen.getByRole('button', { name: '拍板' }))
    const confirmBtn = await screen.findByRole('button', { name: '留底 + 拆归合同' })
    fireEvent.click(confirmBtn)

    await waitFor(() =>
      expect(apiMock.decideTriageJob).toHaveBeenCalledWith(101, { action: 'hybrid' }),
    )
  })
})
