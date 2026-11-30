// @vitest-environment jsdom
/**
 * 证据明细表单测（jsdom）。
 *
 * 钉住三件事：
 * - 八列表头齐全、状态列在最右，枚举经标签表翻成中文；
 * - 空态给「新增第一条证据」的出路，点行能开抽屉；
 * - 三态优先级 error > loading > empty（查询失败不能装成「没有证据」）。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { AuditFinding, EvidenceItem } from '../types'
import { EvidenceTable } from './EvidenceTable'

function item(over: Partial<EvidenceItem> & { id: number }): EvidenceItem {
  const { id, ...rest } = over
  return {
    id,
    order: id,
    name: '借款合同',
    purpose: '证明借款关系成立',
    file_name: '借款合同.pdf',
    file_size: 1536,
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
    ...rest,
  }
}

type TableProps = Parameters<typeof EvidenceTable>[0]

function renderTable(over: Partial<TableProps> = {}) {
  const props: TableProps = {
    items: [],
    error: null,
    isPending: false,
    onRetry: vi.fn(),
    onCreate: vi.fn(),
    findingsByItem: new Map<number | null, AuditFinding[]>(),
    selectedItemId: null,
    onOpenItem: vi.fn(),
    ...over,
  }
  // 表格本身不取数；仍包一层 QueryClient，与面板 / 抽屉测试保持同一挂载条件
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <EvidenceTable {...props} />
    </QueryClientProvider>,
  )
  return props
}

describe('EvidenceTable · 列与行', () => {
  it('八列表头齐全，状态列（体检）在最右', () => {
    renderTable({ items: [item({ id: 1 })] })

    const headers = screen.getAllByRole('columnheader').map((th) => th.textContent)
    expect(headers).toEqual(['序号', '证据名称', '证明目的', '种类', '方向', '原件', '页码', '体检'])
  })

  it('枚举翻中文、页码用后端显示串，证明目的单行截断、未上传文件的条目给提示', () => {
    const withoutFile = item({
      id: 2,
      order: 2,
      name: '转账凭证',
      purpose: '',
      evidence_type: 'electronic',
      direction: 'opponent',
      original_status: 'copy_only',
      page_range_display: '',
      has_file: false,
    })
    renderTable({ items: [item({ id: 1 }), withoutFile] })

    expect(screen.getByText('借款合同')).toBeTruthy()
    expect(screen.getByText('书证')).toBeTruthy()
    expect(screen.getByText('我方证据')).toBeTruthy()
    expect(screen.getByText('有原件')).toBeTruthy()
    expect(screen.getByText('1-2')).toBeTruthy()
    expect(screen.getByText('电子数据')).toBeTruthy()
    expect(screen.getByText('对方证据')).toBeTruthy()
    expect(screen.getByText('仅复印件')).toBeTruthy()
    expect(screen.getByText('未上传文件')).toBeTruthy()
    expect(screen.getByText('证明借款关系成立').className).toContain('line-clamp-1')
  })

  it('体检列显示该条 findings 数，红色优先于黄色', () => {
    const findingsByItem = new Map<number | null, AuditFinding[]>([
      [1, [{ code: 'no_original', severity: 'red', item_id: 1, title: '缺原件', detail: '' }]],
      [
        2,
        [
          { code: 'no_purpose', severity: 'yellow', item_id: 2, title: '证明目的为空', detail: '' },
          { code: 'no_page', severity: 'yellow', item_id: 2, title: '缺少页码', detail: '' },
        ],
      ],
    ])
    renderTable({ items: [item({ id: 1 }), item({ id: 2, order: 2 })], findingsByItem })

    expect(screen.getByTitle('1 条体检发现').textContent).toBe('1')
    expect(screen.getByTitle('2 条体检发现').textContent).toBe('2')
  })

  it('点行打开对应明细', () => {
    const props = renderTable({ items: [item({ id: 1 })] })

    fireEvent.click(screen.getByText('借款合同').closest('tr') as HTMLElement)
    expect(props.onOpenItem).toHaveBeenCalledWith(expect.objectContaining({ id: 1 }))
  })
})

describe('EvidenceTable · 三态', () => {
  it('空态给「新增第一条证据」的出路', () => {
    const props = renderTable()
    fireEvent.click(screen.getByRole('button', { name: '新增第一条证据' }))
    expect(props.onCreate).toHaveBeenCalledTimes(1)
  })

  it('error > loading：有错误时不再渲染加载 / 空态', () => {
    renderTable({ items: [], error: new Error('boom'), isPending: true })

    expect(screen.getByRole('alert').textContent).toContain('boom')
    expect(screen.queryByRole('status')).toBeNull()
    expect(screen.queryByText('这份清单还没有证据')).toBeNull()
    expect(screen.queryByRole('button', { name: '新增第一条证据' })).toBeNull()
  })

  it('loading > empty：请求未回时只显示加载，不抢先报「没有证据」', () => {
    renderTable({ items: [], isPending: true })

    expect(screen.getByRole('status').textContent).toContain('加载证据')
    expect(screen.queryByText('这份清单还没有证据')).toBeNull()
  })
})
