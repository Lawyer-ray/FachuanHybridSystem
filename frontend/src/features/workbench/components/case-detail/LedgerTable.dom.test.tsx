// @vitest-environment jsdom
/**
 * LedgerTable 通用宽表：列渲染、拖拽把手存在 + 键盘调宽 + 指针拖拽、列显隐切换、
 * 密度切换、恢复默认、排序、空态、行点击。
 */
import { useState } from 'react'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { LedgerTable, type LedgerColumnSpec } from './LedgerTable'
import { defaultColumnState, type LedgerColumnState } from './ledger-columns'

interface Row {
  id: string
  name: string
  amount: string
}

const ROWS: Row[] = [
  { id: 'a', name: '示例甲公司', amount: '¥1,000' },
  { id: 'b', name: '示例乙公司', amount: '¥2,000' },
]

const COLUMNS: LedgerColumnSpec<Row>[] = [
  { id: 'name', label: '案件名称', defaultWidth: 200, minWidth: 120, defaultVisible: true, sortable: true, render: (r) => r.name },
  { id: 'amount', label: '标的额', defaultWidth: 120, minWidth: 80, align: 'right', defaultVisible: true, sortable: true, render: (r) => r.amount },
  { id: 'hidden', label: '备注', defaultWidth: 100, minWidth: 60, defaultVisible: false, render: (r) => `备注-${r.id}` },
]

function Wrapper(props: { rows?: Row[]; onRowClick?: (row: Row) => void; initiallyHidden?: boolean }) {
  const [state, setState] = useState<LedgerColumnState>(() => {
    const base = defaultColumnState(COLUMNS)
    if (!props.initiallyHidden) return base
    return { ...base, columns: base.columns.map((c) => (c.id === 'amount' ? { ...c, visible: false } : c)) }
  })
  const [sort, setSort] = useState<{ id: string; dir: 'asc' | 'desc' } | null>(null)
  return (
    <LedgerTable
      rows={props.rows ?? ROWS}
      columns={COLUMNS}
      columnState={state}
      onColumnStateChange={setState}
      rowKey={(r) => r.id}
      onRowClick={props.onRowClick}
      sort={sort}
      onSort={setSort}
    />
  )
}

describe('LedgerTable 渲染与语义', () => {
  it('按可见列渲染表头与行，首列 sticky left-0、表头 scope=col、隐藏列不出现', () => {
    render(<Wrapper />)
    const headers = screen.getAllByRole('columnheader')
    expect(headers.map((h) => h.querySelector('span, button')?.textContent)).toEqual(['案件名称', '标的额'])
    expect(headers[0]!.getAttribute('scope')).toBe('col')
    expect(headers[0]!.className).toContain('sticky')
    expect(headers[0]!.className).toContain('top-0')
    expect(headers[0]!.className).toContain('left-0')

    const bodyRows = screen.getAllByRole('row')
    expect(bodyRows).toHaveLength(3) // 表头 + 2 行
    expect(screen.getByText('示例甲公司')).toBeTruthy()
    expect(screen.getByText('¥2,000')).toBeTruthy()
    expect(screen.queryByText('备注-a')).toBeNull()

    // 首列 td 也 sticky left-0 + 不透明底
    const firstCell = within(bodyRows[1]!).getAllByRole('cell')[0]!
    expect(firstCell.className).toContain('sticky')
    expect(firstCell.className).toContain('left-0')
    expect(firstCell.className).toContain('bg-card')
  })

  it('列头右缘有拖拽把手：role=separator + aria-orientation + 中文 aria-label', () => {
    render(<Wrapper />)
    const handle = screen.getByRole('separator', { name: '调整列宽 案件名称' })
    expect(handle.getAttribute('aria-orientation')).toBe('vertical')
    expect(handle.getAttribute('aria-valuenow')).toBe('200')
    expect(handle.getAttribute('tabindex')).toBe('0')
  })

  it('键盘调宽：ArrowRight +10、ArrowLeft -10，且不低于 minWidth', () => {
    render(<Wrapper />)
    const handle = screen.getByRole('separator', { name: '调整列宽 案件名称' })
    fireEvent.keyDown(handle, { key: 'ArrowRight' })
    expect(handle.getAttribute('aria-valuenow')).toBe('210')
    fireEvent.keyDown(handle, { key: 'ArrowLeft' })
    fireEvent.keyDown(handle, { key: 'ArrowLeft' })
    expect(handle.getAttribute('aria-valuenow')).toBe('190')
    // 连按到低于 minWidth 则停在 120
    for (let i = 0; i < 12; i++) fireEvent.keyDown(handle, { key: 'ArrowLeft' })
    expect(handle.getAttribute('aria-valuenow')).toBe('120')
  })

  it('指针拖拽调宽：pointerdown → pointermove → pointerup，宽度随位移变化', () => {
    render(<Wrapper />)
    const handle = screen.getByRole('separator', { name: '调整列宽 案件名称' })
    fireEvent.pointerDown(handle, { button: 0, clientX: 100 })
    fireEvent.pointerMove(window, { clientX: 160 })
    expect(handle.getAttribute('aria-valuenow')).toBe('260')
    fireEvent.pointerMove(window, { clientX: 50 })
    expect(handle.getAttribute('aria-valuenow')).toBe('150')
    fireEvent.pointerUp(window)
    // 松手后继续移动不再生效
    fireEvent.pointerMove(window, { clientX: 300 })
    expect(handle.getAttribute('aria-valuenow')).toBe('150')
  })
})

describe('LedgerTable 列设置 popover', () => {
  it('点「列」打开 dialog：勾选隐藏列后立即渲染该列；取消勾选移除', () => {
    render(<Wrapper />)
    expect(screen.queryByText('备注-a')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '列设置' }))
    const dialog = screen.getByRole('dialog', { name: '列设置' })
    const remark = within(dialog).getByLabelText('备注') as HTMLInputElement
    expect(remark.checked).toBe(false)
    fireEvent.click(remark)
    expect(screen.getByText('备注-a')).toBeTruthy()
    expect(screen.getByText('备注-b')).toBeTruthy()
    fireEvent.click(remark)
    expect(screen.queryByText('备注-a')).toBeNull()
  })

  it('至少保留一列可见：只剩一列时该列复选框 disabled', () => {
    render(<Wrapper initiallyHidden />)
    // 可见列只剩「案件名称」一列
    expect(screen.getAllByRole('columnheader')).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: '列设置' }))
    const dialog = screen.getByRole('dialog', { name: '列设置' })
    const nameBox = within(dialog).getByLabelText('案件名称') as HTMLInputElement
    expect(nameBox.checked).toBe(true)
    expect(nameBox.disabled).toBe(true)
  })

  it('密度切换：从 comfortable 切 compact，容器 data-density 与单元格字号跟随', () => {
    render(<Wrapper />)
    const root = screen.getByTestId('ledger-table')
    expect(root.getAttribute('data-density')).toBe('comfortable')
    const firstCell = within(screen.getAllByRole('row')[1]!).getAllByRole('cell')[0]!
    expect(firstCell.className).toContain('text-body')

    fireEvent.click(screen.getByRole('button', { name: '列设置' }))
    const dialog = screen.getByRole('dialog', { name: '列设置' })
    fireEvent.click(within(dialog).getByLabelText('紧凑'))
    expect(root.getAttribute('data-density')).toBe('compact')
    const compactCell = within(screen.getAllByRole('row')[1]!).getAllByRole('cell')[0]!
    expect(compactCell.className).toContain('text-small')
    expect(compactCell.className).toContain('py-1')
  })

  it('点「恢复默认」：宽度/可见性/密度回到默认', () => {
    render(<Wrapper />)
    const handle = screen.getByRole('separator', { name: '调整列宽 案件名称' })
    fireEvent.keyDown(handle, { key: 'ArrowRight' })
    expect(handle.getAttribute('aria-valuenow')).toBe('210')

    fireEvent.click(screen.getByRole('button', { name: '列设置' }))
    const dialog = screen.getByRole('dialog', { name: '列设置' })
    fireEvent.click(within(dialog).getByLabelText('紧凑'))
    fireEvent.click(within(dialog).getByLabelText('备注'))
    expect(screen.getByTestId('ledger-table').getAttribute('data-density')).toBe('compact')

    fireEvent.click(within(dialog).getByRole('button', { name: '恢复默认' }))
    expect(screen.getByTestId('ledger-table').getAttribute('data-density')).toBe('comfortable')
    expect(screen.getByRole('separator', { name: '调整列宽 案件名称' }).getAttribute('aria-valuenow')).toBe('200')
    expect(screen.queryByText('备注-a')).toBeNull()
    // 恢复默认后关闭面板
    expect(screen.queryByRole('dialog', { name: '列设置' })).toBeNull()
  })

  it('点面板外部或按 Escape 关闭 popover', () => {
    render(<Wrapper />)
    fireEvent.click(screen.getByRole('button', { name: '列设置' }))
    expect(screen.getByRole('dialog', { name: '列设置' })).toBeTruthy()
    fireEvent.pointerDown(document.body)
    expect(screen.queryByRole('dialog', { name: '列设置' })).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: '列设置' }))
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(screen.queryByRole('dialog', { name: '列设置' })).toBeNull()
  })
})

describe('LedgerTable 排序、空态与行点击', () => {
  it('可排序列头是 button，点击在 asc → desc → 清除之间轮转，aria-sort 同步', () => {
    const onSort = vi.fn()
    function SortHarness() {
      const [state, setState] = useState<LedgerColumnState>(() => defaultColumnState(COLUMNS))
      const [sort, setSort] = useState<{ id: string; dir: 'asc' | 'desc' } | null>(null)
      return (
        <LedgerTable
          rows={ROWS}
          columns={COLUMNS}
          columnState={state}
          onColumnStateChange={setState}
          rowKey={(r) => r.id}
          sort={sort}
          onSort={(next) => {
            onSort(next)
            setSort(next)
          }}
        />
      )
    }
    render(<SortHarness />)
    const th = screen.getAllByRole('columnheader')[0]!
    expect(th.getAttribute('aria-sort')).toBe('none')
    const btn = within(th).getByRole('button', { name: /案件名称/ })
    fireEvent.click(btn)
    expect(th.getAttribute('aria-sort')).toBe('ascending')
    fireEvent.click(btn)
    expect(th.getAttribute('aria-sort')).toBe('descending')
    fireEvent.click(btn)
    expect(th.getAttribute('aria-sort')).toBe('none')
    expect(onSort).toHaveBeenLastCalledWith(null)
  })

  it('不传 onSort 时不渲染排序按钮、表头无 aria-sort', () => {
    function PlainHarness() {
      const [state, setState] = useState<LedgerColumnState>(() => defaultColumnState(COLUMNS))
      return (
        <LedgerTable
          rows={ROWS}
          columns={COLUMNS}
          columnState={state}
          onColumnStateChange={setState}
          rowKey={(r) => r.id}
        />
      )
    }
    render(<PlainHarness />)
    const th = screen.getAllByRole('columnheader')[0]!
    expect(th.getAttribute('aria-sort')).toBeNull()
    expect(within(th).queryByRole('button')).toBeNull()
  })

  it('空行时展示 EmptyBlock，仍保留工具条（可再打开列设置）', () => {
    render(<Wrapper rows={[]} />)
    expect(screen.getByText('暂无数据')).toBeTruthy()
    expect(screen.queryByRole('table')).toBeNull()
    expect(screen.getByRole('button', { name: '列设置' })).toBeTruthy()
  })

  it('onRowClick：点击行与键盘 Enter 都能触发；无 onRowClick 时行不可聚焦', () => {
    const onRowClick = vi.fn()
    render(<Wrapper onRowClick={onRowClick} />)
    const row = screen.getAllByRole('row')[1]!
    fireEvent.click(row)
    expect(onRowClick).toHaveBeenCalledWith(ROWS[0])
    fireEvent.keyDown(row, { key: 'Enter' })
    expect(onRowClick).toHaveBeenCalledTimes(2)
    expect(row.getAttribute('tabindex')).toBe('0')

    onRowClick.mockClear()
    render(
      <LedgerTable
        rows={ROWS}
        columns={COLUMNS}
        columnState={defaultColumnState(COLUMNS)}
        onColumnStateChange={() => {}}
        rowKey={(r) => r.id}
      />,
    )
    const plainRow = screen.getAllByRole('row').at(-1)!
    expect(plainRow.getAttribute('tabindex')).toBeNull()
  })
})
