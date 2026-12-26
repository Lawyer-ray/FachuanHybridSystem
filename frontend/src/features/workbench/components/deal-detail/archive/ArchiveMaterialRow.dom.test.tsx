// @vitest-environment jsdom
/**
 * 一条归档材料（`ArchiveMaterialRow`）的三个约定。
 *
 * 1. **删除是「请求确认」不是「删除」**：这一行的按钮只回调 `onRequestDelete`，
 *    真正调用后端的是外层那个 AlertDialog（`window.confirm` 在 Electron 里会挂住整窗）。
 *    删除请求在飞（`busy === 'delete:<id>'`）时必须禁用，否则双击会删两次。
 * 2. **「非 A4」小签要说清是哪一种不是 A4**：PDF 报「3/4 页不是 A4」，Word 只能报
 *    「页面设置不是 A4」——后者数不出页数（不渲染），写成「0/0 页」是假话。
 *    小签存在的前提是**生成之前**就能看见（生成时的自动转换是事后）。
 * 3. **拖拽要有可读的反馈**：被拖的那一行降透明度、悬停的那一行画插入线。
 *    50 条材料里整行高亮会分不清是「替换」还是「插入」，所以落点只画一根左侧短线。
 */
import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { ArchiveA4Miss, ArchiveMaterial } from '../../../api'
import { ArchiveDndProvider } from './ArchiveDnd'
import { ArchiveMaterialRow } from './ArchiveMaterialRow'

const MAT = (id: number, name: string, sourceLabel = '手动上传'): ArchiveMaterial => ({
  id,
  original_filename: name,
  category: 'archive_upload',
  source: 'manual',
  source_label: sourceLabel,
  order: 0,
})

function renderRows({
  materials = [MAT(11, '甲.pdf'), MAT(12, '乙.pdf')],
  busy = null,
  a4By = {},
}: {
  materials?: ArchiveMaterial[]
  busy?: string | null
  a4By?: Record<number, ArchiveA4Miss>
} = {}) {
  const onPreview = vi.fn()
  const onRequestDelete = vi.fn()
  const onDrop = vi.fn()
  const utils = render(
    <ArchiveDndProvider onDrop={onDrop}>
      <ul>
        {materials.map((m, i) => (
          <ArchiveMaterialRow
            key={m.id}
            material={m}
            code="lt_4"
            index={i}
            busy={busy}
            onPreview={() => onPreview(m)}
            onRequestDelete={() => onRequestDelete(m)}
            a4={a4By[m.id]}
          />
        ))}
      </ul>
    </ArchiveDndProvider>,
  )
  return { ...utils, onPreview, onRequestDelete, onDrop }
}

describe('材料的两个入口：名称与眼睛是同一个预览', () => {
  it('点名称预览，点眼睛也是预览（那颗眼睛是给窄屏下名字被截断时用的）', () => {
    const { onPreview } = renderRows()
    fireEvent.click(screen.getByRole('button', { name: '甲.pdf' }))
    expect(onPreview).toHaveBeenCalledTimes(1)
    expect(onPreview.mock.calls[0]?.[0]).toMatchObject({ id: 11, original_filename: '甲.pdf' })

    fireEvent.click(screen.getByRole('button', { name: '预览 乙.pdf' }))
    expect(onPreview).toHaveBeenCalledTimes(2)
    expect(onPreview.mock.calls[1]?.[0]).toMatchObject({ id: 12 })
  })

  it('来源药丸照后端给的标签显示（「自动生成」/「合同正本」/「发票」都两个到四个字）', () => {
    renderRows({ materials: [MAT(11, '甲.pdf', '自动生成'), MAT(12, '乙.pdf', '合同正本')] })
    expect(screen.getByText('自动生成')).toBeTruthy()
    expect(screen.getByText('合同正本')).toBeTruthy()
  })
})

describe('删除：只发「请求确认」，删除请求在飞时禁用', () => {
  it('点删除只回调 onRequestDelete（真删由外层确认弹窗做，不是 window.confirm）', () => {
    const { onRequestDelete } = renderRows()
    fireEvent.click(screen.getByRole('button', { name: '删除 甲.pdf' }))
    expect(onRequestDelete).toHaveBeenCalledTimes(1)
    expect(onRequestDelete.mock.calls[0]?.[0]).toMatchObject({ id: 11 })
  })

  it('delete:<id> 在跑 → 只有那一行禁用并转圈，别的行照常（避免双击删两次）', () => {
    const { onRequestDelete } = renderRows({ busy: 'delete:11' })
    const deleting = screen.getByRole('button', { name: '删除 甲.pdf' }) as HTMLButtonElement
    expect(deleting.disabled).toBe(true)
    fireEvent.click(deleting)
    expect(onRequestDelete).not.toHaveBeenCalled()

    const other = screen.getByRole('button', { name: '删除 乙.pdf' }) as HTMLButtonElement
    expect(other.disabled).toBe(false)
    fireEvent.click(other)
    expect(onRequestDelete).toHaveBeenCalledTimes(1)
  })
})

describe('非 A4 小签：生成之前就看见', () => {
  it('PDF 报「几页不是 A4」、Word 只报「页面设置不是 A4」（数不出页数，不能写成 0/0 页）', () => {
    renderRows({
      a4By: {
        11: { material_id: 11, filename: '甲.pdf', kind: 'pdf', pages: 4, non_a4_pages: 3, sizes: ['612×792'] },
        12: { material_id: 12, filename: '乙.pdf', kind: 'docx', pages: 0, non_a4_pages: 0, sizes: ['612×792'] },
      },
    })
    const jia = within(screen.getByText('甲.pdf').closest('li') as HTMLElement).getByText('非 A4')
    expect(jia.getAttribute('title')).toBe('这份材料有 3/4 页不是 A4（612×792）；生成卷宗时会自动缩成 A4')
    const yi = within(screen.getByText('乙.pdf').closest('li') as HTMLElement).getByText('非 A4')
    expect(yi.getAttribute('title')).toBe('这份 Word 的页面设置不是 A4（612×792）；生成卷宗时会自动缩成 A4')
  })

  it('没被体检标出来的行不挂小签', () => {
    renderRows()
    expect(screen.queryByText('非 A4')).toBeNull()
  })
})

describe('拖拽反馈：被拖的那行变淡、悬停的那行画插入线', () => {
  it('拖起甲.pdf → 甲降透明度且不给自己画插入线；悬停到乙上方 → 乙画插入线', () => {
    renderRows()
    const jia = screen.getByText('甲.pdf').closest('li') as HTMLElement
    const yi = screen.getByText('乙.pdf').closest('li') as HTMLElement
    // 落点提示是这一根 2px 的短线：`bg-foreground` 在整行里只有它和手柄不用这个色
    const insertionLine = (row: HTMLElement) =>
      [...row.children].some((el) => (el.getAttribute('class') ?? '').includes('bg-foreground'))

    expect(insertionLine(yi)).toBe(false)

    fireEvent.dragStart(jia)
    expect(jia.className).toContain('opacity-40')
    // 自己悬停在自己身上不画线（否则看起来像要插到自己前面）
    fireEvent.dragOver(jia)
    expect(insertionLine(jia)).toBe(false)

    fireEvent.dragOver(yi)
    expect(insertionLine(yi)).toBe(true)
    // 乙没被拖，不该变淡
    expect(yi.className).not.toContain('opacity-40')

    fireEvent.dragEnd(jia)
    expect(jia.className).not.toContain('opacity-40')
  })

  it('拖拽落库的动作由外层持有（这里只报告，不自己调接口）', () => {
    const { onDrop } = renderRows()
    // 只是拖起来又放下、没落到任何落点：不许结算
    fireEvent.dragStart(screen.getByText('甲.pdf').closest('li') as HTMLElement)
    fireEvent.dragEnd(screen.getByText('甲.pdf').closest('li') as HTMLElement)
    expect(onDrop).not.toHaveBeenCalled()
  })
})

describe('触屏排序替代入口（上移 / 下移）', () => {
  it('pointer-coarse 下渲染上/下移按钮，两端分别禁用（第一行不能上移，最后一行不能下移）', () => {
    const onMove = vi.fn()
    render(
      <ArchiveDndProvider onDrop={vi.fn()}>
        <ul>
          {[MAT(11, '甲.pdf'), MAT(12, '乙.pdf')].map((m, i) => (
            <ArchiveMaterialRow
              key={m.id}
              material={m}
              code="lt_4"
              index={i}
              busy={null}
              onPreview={vi.fn()}
              onRequestDelete={vi.fn()}
              onMoveUp={() => onMove(m, -1)}
              onMoveDown={() => onMove(m, 1)}
              canMoveUp={i > 0}
              canMoveDown={i < 2 - 1}
            />
          ))}
        </ul>
      </ArchiveDndProvider>,
    )
    const upFirst = screen.getByRole('button', { name: '上移 甲.pdf' }) as HTMLButtonElement
    const downFirst = screen.getByRole('button', { name: '下移 甲.pdf' }) as HTMLButtonElement
    const upLast = screen.getByRole('button', { name: '上移 乙.pdf' }) as HTMLButtonElement
    const downLast = screen.getByRole('button', { name: '下移 乙.pdf' }) as HTMLButtonElement
    expect(upFirst.disabled).toBe(true)
    expect(downLast.disabled).toBe(true)
    expect(downFirst.disabled).toBe(false)
    expect(upLast.disabled).toBe(false)
    fireEvent.click(downFirst)
    expect(onMove).toHaveBeenCalledWith(expect.objectContaining({ id: 11 }), 1)
    fireEvent.click(upLast)
    expect(onMove).toHaveBeenCalledWith(expect.objectContaining({ id: 12 }), -1)
  })

  it('不给 onMoveUp/onMoveDown（旧调用方）→ 不渲染上/下移按钮', () => {
    renderRows()
    expect(screen.queryByRole('button', { name: /^上移/ })).toBeNull()
    expect(screen.queryByRole('button', { name: /^下移/ })).toBeNull()
  })
})

describe('触屏跨项移动（「移动到…」菜单）', () => {
  it('pointer-coarse 下渲染移动到按钮；传 moveTargets 时点开菜单可选项', async () => {
    const onMoveTo = vi.fn()
    render(
      <ArchiveDndProvider onDrop={vi.fn()}>
        <ul>
          <ArchiveMaterialRow
            material={MAT(11, '甲.pdf')}
            code="lt_1"
            index={0}
            busy={null}
            onPreview={vi.fn()}
            onRequestDelete={vi.fn()}
            onMoveToItem={onMoveTo}
            moveTargets={[{ code: 'lt_2', name: '办案质量监督卡' }, { code: 'lt_3', name: '证据目录' }]}
          />
        </ul>
      </ArchiveDndProvider>,
    )
    const trigger = screen.getByRole('button', { name: '移动到其他清单项 甲.pdf' })
    expect(trigger).toBeTruthy()
    fireEvent.pointerDown(trigger, { button: 0, ctrlKey: false })
    const item = await screen.findByRole('menuitem', { name: '移动到「办案质量监督卡」' })
    fireEvent.click(item)
    expect(onMoveTo).toHaveBeenCalledWith('lt_2')
  })

  it('不传 moveTargets / 空候选 → 不渲染移动到按钮', () => {
    renderRows()
    expect(screen.queryByRole('button', { name: /^移动到其他清单项/ })).toBeNull()
  })
})
