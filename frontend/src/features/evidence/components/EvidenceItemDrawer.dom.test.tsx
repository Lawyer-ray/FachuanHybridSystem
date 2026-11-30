// @vitest-environment jsdom
/**
 * 证据明细抽屉单测（jsdom）。
 *
 * 只锁新建链路的两道闸：
 * - 名称为空时不发 create 请求，就地给必填提示；
 * - 填了名称点保存 → 以 listId + 草稿调 createItem，成功后关抽屉。
 *
 * mock 只打 `../api`（barrel）并用 importOriginal 保留真实类型 / 其余函数，
 * 与 material-prep 的 use-material-packs.dom.test.tsx 同一口径。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api')>()
  return {
    ...actual,
    createEvidenceItem: vi.fn(),
    updateEvidenceItem: vi.fn(),
    deleteEvidenceItem: vi.fn(),
    uploadEvidenceItemFile: vi.fn(),
  }
})

import { createEvidenceItem } from '../api'
import type { EvidenceItem } from '../types'
import { EvidenceItemDrawer } from './EvidenceItemDrawer'

const createMock = vi.mocked(createEvidenceItem)

function createdItem(): EvidenceItem {
  return {
    id: 7,
    order: 1,
    name: '借款合同',
    purpose: '证明借款关系成立',
    file_name: '',
    file_size: 0,
    page_count: 0,
    page_start: null,
    page_end: null,
    page_range_display: '',
    direction: '',
    evidence_type: '',
    original_status: '',
    original_location: '',
    source_channel: '',
    three_properties: {},
    cross_examination: {},
    ocr_chars: 0,
    file_hash: '',
    has_file: false,
    created_at: '2026-01-01 00:00:00',
    updated_at: '2026-01-01 00:00:00',
  }
}

function renderDrawer(onClose = vi.fn()) {
  // 每个用例自建 QueryClient（retry:false），避免失败重试把断言拖成超时
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  render(
    <QueryClientProvider client={client}>
      <EvidenceItemDrawer open onClose={onClose} caseId={1} listId={42} item={null} />
    </QueryClientProvider>,
  )
  return onClose
}

describe('EvidenceItemDrawer · 新建', () => {
  it('名称为空时不提交，显示必填提示', async () => {
    const onClose = renderDrawer()

    fireEvent.click(screen.getByRole('button', { name: '保存' }))

    expect(await screen.findByText('请填写证据名称')).toBeTruthy()
    expect(createMock).not.toHaveBeenCalled()
    expect(onClose).not.toHaveBeenCalled()
  })

  it('填名称后保存调用 createItem（带 listId 与草稿），成功后关抽屉', async () => {
    createMock.mockResolvedValue(createdItem())
    const onClose = renderDrawer()

    fireEvent.change(screen.getByLabelText('证据名称'), { target: { value: '借款合同' } })
    fireEvent.change(screen.getByLabelText('证明目的'), { target: { value: '证明借款关系成立' } })
    fireEvent.change(screen.getByLabelText('证据种类'), { target: { value: 'documentary' } })
    fireEvent.click(screen.getByRole('button', { name: '保存' }))

    await waitFor(() => expect(createMock).toHaveBeenCalledTimes(1))
    expect(createMock).toHaveBeenCalledWith(
      42,
      expect.objectContaining({ name: '借款合同', purpose: '证明借款关系成立', evidence_type: 'documentary' }),
    )
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1))
  })
})
