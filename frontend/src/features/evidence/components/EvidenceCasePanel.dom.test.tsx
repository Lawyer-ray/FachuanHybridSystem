// @vitest-environment jsdom
/**
 * 证据面板单测（jsdom）。
 *
 * 两条主路径：
 * - 案件没有清单 → 空态说明（不在前端留一个假的「新建清单」入口）；
 * - 有清单与体检发现 → 展开体检横幅、点一条明细级发现，对应行选中并打开抽屉。
 *
 * mock 只打 `../api`（barrel）并用 importOriginal：hooks 与组件都经同一份 api 出口取数。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api')>()
  return {
    ...actual,
    listCaseEvidenceLists: vi.fn(),
    getEvidenceList: vi.fn(),
    auditEvidenceList: vi.fn(),
    createEvidenceItem: vi.fn(),
    updateEvidenceItem: vi.fn(),
    deleteEvidenceItem: vi.fn(),
    uploadEvidenceItemFile: vi.fn(),
  }
})

import { auditEvidenceList, getEvidenceList, listCaseEvidenceLists } from '../api'
import type { EvidenceAudit, EvidenceCaseLists, EvidenceItem, EvidenceListDetail, EvidenceListSummary } from '../types'
import { EvidenceCasePanel } from './EvidenceCasePanel'

const listsMock = vi.mocked(listCaseEvidenceLists)
const detailMock = vi.mocked(getEvidenceList)
const auditMock = vi.mocked(auditEvidenceList)

function summary(): EvidenceListSummary {
  return {
    id: 11,
    list_type: 'list_1',
    title: '证据清单一',
    order: 1,
    total_pages: 2,
    start_page: 1,
    end_page: 2,
    start_order: 1,
    item_count: 1,
    has_merged_pdf: false,
    page_range_display: '1-2',
    order_range_display: '1-1',
    audit_red: 1,
    audit_yellow: 0,
  }
}

function evidenceItem(): EvidenceItem {
  return {
    id: 5,
    order: 1,
    name: '借款合同',
    purpose: '证明借款关系成立',
    file_name: '借款合同.pdf',
    file_size: 2048,
    page_count: 2,
    page_start: 1,
    page_end: 2,
    page_range_display: '1-2',
    direction: 'our',
    evidence_type: 'documentary',
    original_status: 'has_original',
    original_location: '',
    source_channel: '',
    three_properties: {},
    cross_examination: {},
    ocr_chars: 0,
    file_hash: '',
    has_file: true,
    created_at: '2026-01-01 00:00:00',
    updated_at: '2026-01-01 00:00:00',
  }
}

function renderPanel() {
  // 每个用例自建 QueryClient（retry:false）：失败查询不重试，断言不会挂在重试等待上
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  render(
    <QueryClientProvider client={client}>
      <EvidenceCasePanel caseId={1} />
    </QueryClientProvider>,
  )
}

describe('EvidenceCasePanel', () => {
  it('案件没有证据清单时渲染空态，不渲染表格', async () => {
    listsMock.mockResolvedValue({ case_id: 1, case_name: '某案', lists: [] } satisfies EvidenceCaseLists)

    renderPanel()

    expect(await screen.findByText('本案还没有证据清单')).toBeTruthy()
    expect(screen.queryByRole('table')).toBeNull()
    expect(detailMock).not.toHaveBeenCalled()
    expect(auditMock).not.toHaveBeenCalled()
    // 不再是死胡同：给出去后台创建清单的可点入口（带案件过滤参数）
    const link = screen.getByRole('link', { name: /去后台创建清单/ })
    expect(link.getAttribute('href')).toContain('/admin/evidence/evidencelistproxy/?case__id__exact=1')
    expect(link.getAttribute('target')).toBe('_blank')
  })

  it('展开体检横幅点一条发现：对应行选中并打开抽屉', async () => {
    const list = summary()
    const item = evidenceItem()
    const detail: EvidenceListDetail = { case_id: 1, case_name: '某案', list, items: [item] }
    const audit: EvidenceAudit = {
      list_id: list.id,
      red: 1,
      yellow: 0,
      findings: [
        {
          code: 'missing_original',
          severity: 'red',
          item_id: item.id,
          title: '缺少原件核对',
          detail: '这条证据登记了有原件，但没有上传扫描件',
        },
      ],
    }
    listsMock.mockResolvedValue({ case_id: 1, case_name: '某案', lists: [list] })
    detailMock.mockResolvedValue(detail)
    auditMock.mockResolvedValue(audit)

    renderPanel()

    expect(await screen.findByText('借款合同')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /体检：1 需处理/ }))
    fireEvent.click(await screen.findByRole('button', { name: /缺少原件核对/ }))

    await waitFor(() =>
      expect(screen.getByRole('row', { name: /借款合同/ }).getAttribute('aria-selected')).toBe('true'),
    )
    const drawer = await screen.findByRole('dialog', { name: '借款合同' })
    expect(drawer).toBeTruthy()
  })
})
