// @vitest-environment jsdom
/**
 * 归档清单里的一行（`ArchiveItemRow`）。
 *
 * 钉的是「这一项现在是什么状态、还差什么、能对它做什么」这三件事，全部抄自 admin
 * `finalized_materials.html` 的口径——因为律师已经按 admin 的说法在念这一屏：
 *
 * 1. **状态标记的优先级不能乱**：模板项 ⚡ → 已完成 ✓ → 可检测监督卡 🔍 →
 *    案件材料来源 📋 → 必需未完成 ! → 可选未完成 -。乱的代价是满屏闪电看起来
 *    全都没做，或者模板项显示成「缺」（后端 `completed = has_materials or is_template`，
 *    模板项永远算完成）。
 * 2. **右侧 5 个动作槽固定**：缺哪个就留空位。改成「有几个动作就渲染几个」会把
 *    每行图标错开一列（2026-12-03 用户实指「按钮都没对齐」）。
 * 3. **扫描归位（演示）也算「这一项有东西了」**：勾、可预览、份数都要跟着它走。
 *    它是只读展示行——不可拖、不可删、不写库。
 * 4. **整行是落点**：把别的项里的材料拖到这一行 = 移动到这里（`index: -1` = 追加末尾）。
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { ArchiveA4Miss, ArchiveChecklistItem, ArchiveMaterial } from '../../../api'
import { ArchiveDndProvider } from './ArchiveDnd'
import { ArchiveItemRow } from './ArchiveItemRow'
import { ArchiveMaterialRow } from './ArchiveMaterialRow'

const MAT = (id: number, name: string, sourceLabel = '手动上传'): ArchiveMaterial => ({
  id,
  original_filename: name,
  category: 'archive_upload',
  source: 'manual',
  source_label: sourceLabel,
  order: 0,
})

function item(over: Partial<ArchiveChecklistItem> = {}): ArchiveChecklistItem {
  return {
    code: 'lt_4',
    name: '委托合同、风险告知书',
    template: null,
    required: true,
    auto_detect: null,
    source: 'contract',
    completed: false,
    material_ids: [],
    materials: [],
    has_case_material: false,
    ...over,
  }
}

type RowProps = React.ComponentProps<typeof ArchiveItemRow>

function renderRow(over: Partial<RowProps> = {}) {
  const props: RowProps = {
    index: 4,
    item: item(),
    busy: null,
    onPickUpload: vi.fn(),
    onPreviewMaterial: vi.fn(),
    onRequestDeleteMaterial: vi.fn(),
    onOpenItem: vi.fn(),
    onPreviewTemplate: vi.fn(),
    ...over,
  }
  const onDrop = vi.fn()
  const utils = render(
    <ArchiveDndProvider onDrop={onDrop}>
      <ul>
        <ArchiveItemRow {...props} />
      </ul>
    </ArchiveDndProvider>,
  )
  return { ...utils, props, onDrop }
}

/**
 * 状态标记是图标 + title（悬停提示就是它的文案）：按 title 取，比按 DOM 顺序猜「第几个 span」稳。
 * 这里取的是该 title 的元素存在/不存在，而不是它的样式。
 */
function hasBadge(title: string): boolean {
  return screen.queryByTitle(title) != null
}

describe('状态标记：优先级照 admin，一行只允许一个', () => {
  it('模板项永远是 ⚡（后端 completed 恒真，不能显示成「缺」，也不显示成 ✓）', () => {
    renderRow({ item: item({ template: 'case_cover', completed: true, source: 'template' }) })
    expect(hasBadge('系统可自动生成')).toBe(true)
    expect(hasBadge('已完成')).toBe(false)
  })

  it('已完成的普通项是 ✓；已完成时不再提「可从案件材料同步」', () => {
    renderRow({ item: item({ completed: true, has_case_material: true }) })
    expect(hasBadge('已完成')).toBe(true)
    expect(hasBadge('必需项未完成')).toBe(false)
    expect(screen.queryByText('可从案件材料同步')).toBeNull()
  })

  it('监督卡项未完成 → 🔍（可自动识别），不是「!」', () => {
    renderRow({ item: item({ auto_detect: 'supervision_card', source: 'manual' }) })
    expect(hasBadge('可从监督卡自动识别（点右侧扫描图标）')).toBe(true)
    expect(hasBadge('必需项未完成')).toBe(false)
  })

  it('案件材料来源（has_case_material）→ 📋，并挂「可从案件材料同步」', () => {
    renderRow({ item: item({ has_case_material: true, source: 'case' }) })
    expect(hasBadge('案件材料来源')).toBe(true)
    expect(screen.getByText('可从案件材料同步')).toBeTruthy()
  })

  it('source=case 但没有可同步文件 → 仍是 📋，但**不**承诺能同步', () => {
    renderRow({ item: item({ source: 'case', has_case_material: false }) })
    expect(hasBadge('案件材料来源')).toBe(true)
    expect(screen.queryByText('可从案件材料同步')).toBeNull()
  })

  it('必需未完成 → !，可选未完成 → -（两者不一样，缺了必填是要拦归档的）', () => {
    const { unmount } = renderRow({ item: item({ required: true }) })
    expect(hasBadge('必需项未完成')).toBe(true)
    unmount()

    renderRow({ item: item({ required: false }) })
    expect(hasBadge('可选项未完成')).toBe(true)
    expect(hasBadge('必需项未完成')).toBe(false)
  })
})

describe('抬头：序号、名称、来源、份数', () => {
  it('序号是展示序号（1 基），来源换成中文，份数只在有材料时显示', () => {
    renderRow({ index: 7, item: item({ completed: true, materials: [MAT(11, '甲.pdf')] }) })
    expect(screen.getByRole('button', { name: /7\.\s*委托合同、风险告知书/ })).toBeTruthy()
    expect(screen.getByText('合同正本')).toBeTruthy()
    expect(screen.getByText('(1)')).toBeTruthy()
    expect(screen.getByText('必填')).toBeTruthy()
  })

  it('没有材料时不显示「(0)」（0 是个噪音）', () => {
    renderRow({ item: item() })
    expect(screen.queryByText('(0)')).toBeNull()
  })

  it('后端给了没见过的 source → 原样显示，不吞成空白', () => {
    renderRow({ item: item({ source: 'ocr_v2' }) })
    expect(screen.getByText('ocr_v2')).toBeTruthy()
  })
})

describe('右侧动作槽：缺哪个留空位，但每颗都落在同一列', () => {
  it('已完成的普通项：名称可点开预览合并件、下载走 attachment、上传仍在', () => {
    const { props } = renderRow({ item: item({ completed: true }) })

    fireEvent.click(screen.getByRole('button', { name: /委托合同、风险告知书/ }))
    expect(props.onOpenItem).toHaveBeenCalledWith('lt_4', true)

    fireEvent.click(screen.getByRole('button', { name: '下载合并后的材料' }))
    expect(props.onOpenItem).toHaveBeenCalledWith('lt_4', false)

    fireEvent.click(screen.getByRole('button', { name: '上传文件到这一项' }))
    expect(props.onPickUpload).toHaveBeenCalledWith('lt_4')
  })

  it('未完成的普通项：名称不可点（没有合并件可看），也没有下载', () => {
    const { props } = renderRow({ item: item({ completed: false }) })
    const name = screen.getByRole('button', { name: /委托合同、风险告知书/ }) as HTMLButtonElement
    expect(name.disabled).toBe(true)
    fireEvent.click(name)
    expect(props.onOpenItem).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: '下载合并后的材料' })).toBeNull()
    // 上传是唯一能把它变成已完成的手段，必须在
    expect(screen.getByRole('button', { name: '上传文件到这一项' })).toBeTruthy()
  })

  it('模板项：预览替换词 + 单独重新生成 + 下载，没有「上传」（模板不是传进来的）', () => {
    const { props } = renderRow({
      item: item({ template: 'case_cover', completed: true, source: 'template' }),
      onGenerateDoc: vi.fn(),
    })

    fireEvent.click(screen.getByRole('button', { name: /预览替换词/ }))
    expect(props.onPreviewTemplate).toHaveBeenCalledWith(expect.objectContaining({ code: 'lt_4' }))

    fireEvent.click(screen.getByRole('button', { name: /单独重新生成这一份归档文书/ }))
    expect((props.onGenerateDoc as ReturnType<typeof vi.fn>)).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole('button', { name: '下载合并后的材料' }))
    expect(props.onOpenItem).toHaveBeenCalledWith('lt_4', false)

    expect(screen.queryByRole('button', { name: '上传文件到这一项' })).toBeNull()
  })

  it('律师办案工作日记：正文不是模板套出来的，单独一个入口', () => {
    const onGenerateWorkLog = vi.fn()
    renderRow({
      item: item({ template: 'lawyer_work_log', completed: true, source: 'template' }),
      onGenerateWorkLog,
    })
    fireEvent.click(screen.getByRole('button', { name: /生成律师办案工作日记正文/ }))
    expect(onGenerateWorkLog).toHaveBeenCalledTimes(1)
  })

  it('别的模板项没有工作日记入口；没传回调时也不渲染（不给一颗点了没反应的按钮）', () => {
    renderRow({ item: item({ template: 'case_cover', completed: true, source: 'template' }), onGenerateWorkLog: vi.fn() })
    expect(screen.queryByRole('button', { name: /生成律师办案工作日记正文/ })).toBeNull()
  })

  it('监督卡项：扫描图标 → 从合同 PDF 里认页', () => {
    const onDetectCard = vi.fn()
    renderRow({ item: item({ auto_detect: 'supervision_card' }), onDetectCard })
    fireEvent.click(screen.getByRole('button', { name: /检测办案质量监督卡/ }))
    expect(onDetectCard).toHaveBeenCalledTimes(1)
  })

  it('上传中：只有这一行的上传槽转圈并改写 title（其余行不受影响）', () => {
    renderRow({ item: item(), busy: 'upload:lt_4' })
    expect(screen.getByRole('button', { name: '上传中…' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: '上传文件到这一项' })).toBeNull()
  })
})

describe('材料区与扫描归位', () => {
  it('子材料逐行渲染：预览 / 删除回调带上被点的那一份', () => {
    const { props } = renderRow({ item: item({ completed: true, materials: [MAT(11, '甲.pdf'), MAT(12, '乙.pdf')] }) })

    fireEvent.click(screen.getByRole('button', { name: '预览 乙.pdf' }))
    expect(props.onPreviewMaterial).toHaveBeenCalledWith(expect.objectContaining({ id: 12 }))

    fireEvent.click(screen.getByRole('button', { name: '删除 甲.pdf' }))
    expect(props.onRequestDeleteMaterial).toHaveBeenCalledWith(expect.objectContaining({ id: 11 }))
  })

  it('A4 体检结果按材料 id 挂到对应行上（同一项里只标那一份）', () => {
    const a4ByMaterialId = new Map<number, ArchiveA4Miss>([
      [12, { material_id: 12, filename: '乙.pdf', kind: 'pdf', pages: 2, non_a4_pages: 1, sizes: ['612×792'] }],
    ])
    renderRow({ item: item({ completed: true, materials: [MAT(11, '甲.pdf'), MAT(12, '乙.pdf')] }), a4ByMaterialId })

    const jia = within(screen.getByText('甲.pdf').closest('li') as HTMLElement)
    const yi = within(screen.getByText('乙.pdf').closest('li') as HTMLElement)
    expect(jia.queryByText('非 A4')).toBeNull()
    expect(yi.getByText('非 A4')).toBeTruthy()
  })

  it('扫描归位：材料行长在这一项里、标「扫描归位」、把这一项点亮并算进份数', () => {
    renderRow({ item: item({ completed: false }), scanDocs: ['阅卷笔录（扫描件）.pdf'] })

    expect(screen.getByText('阅卷笔录（扫描件）.pdf')).toBeTruthy()
    expect(screen.getByText('扫描归位')).toBeTruthy()
    // 演出补进来的材料也算「有东西了」：勾点亮、份数 +1、名称变成可预览
    expect(hasBadge('已完成')).toBe(true)
    expect(screen.getByText('(1)')).toBeTruthy()
    const name = screen.getByRole('button', { name: /委托合同、风险告知书/ }) as HTMLButtonElement
    expect(name.disabled).toBe(false)
  })

  it('扫描归位行是只读的：没有删除 / 预览按钮（后端根本没有这条，挂了也删不掉）', () => {
    renderRow({ item: item(), scanDocs: ['阅卷笔录（扫描件）.pdf'] })
    const row = screen.getByText('阅卷笔录（扫描件）.pdf').closest('li') as HTMLElement
    expect(within(row).queryAllByRole('button')).toHaveLength(0)
    expect(row.getAttribute('draggable')).toBeNull()
  })
})

describe('扫描归位行的淡入：没有 rAF 的环境也不能永远看不见', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('有 rAF：先挂透明、下一帧再淡入（「它刚被扫进来」的那一下）', async () => {
    renderRow({ item: item(), scanDocs: ['阅卷笔录（扫描件）.pdf'] })
    const row = screen.getByText('阅卷笔录（扫描件）.pdf').closest('li') as HTMLElement
    expect(row.className).toContain('opacity-0')
    await waitFor(() => expect(row.className).toContain('opacity-100'))
  })

  it('环境里没有 requestAnimationFrame（旧 WebView / 部分夹具）→ 直接显示，不卡在透明', () => {
    vi.stubGlobal('requestAnimationFrame', undefined)
    renderRow({ item: item(), scanDocs: ['阅卷笔录（扫描件）.pdf'] })
    const row = screen.getByText('阅卷笔录（扫描件）.pdf').closest('li') as HTMLElement
    expect(row.className).toContain('opacity-100')
    expect(row.className).not.toContain('opacity-0')
  })
})

describe('整行是落点：别的项的材料拖到这一行 = 移动到这里', () => {
  it('拖起别项的材料、落到本行 → onDrop 收到 index:-1（追加到本项末尾）', () => {
    const onDrop = vi.fn()
    render(
      <ArchiveDndProvider onDrop={onDrop}>
        <ul>
          <ArchiveMaterialRow
            material={MAT(21, '丙.pdf')}
            code="lt_10"
            index={0}
            busy={null}
            onPreview={vi.fn()}
            onRequestDelete={vi.fn()}
          />
          <ArchiveItemRow
            index={4}
            item={item()}
            busy={null}
            onPickUpload={vi.fn()}
            onPreviewMaterial={vi.fn()}
            onRequestDeleteMaterial={vi.fn()}
            onOpenItem={vi.fn()}
            onPreviewTemplate={vi.fn()}
          />
        </ul>
      </ArchiveDndProvider>,
    )

    const source = screen.getByText('丙.pdf').closest('li') as HTMLElement
    const target = screen.getByText('委托合同、风险告知书').closest('li') as HTMLElement
    expect(target.className).not.toContain('ring-1')

    fireEvent.dragStart(source)
    fireEvent.dragOver(target)
    // 悬停在被拖材料所属项**之外**才高亮：同一项内的拖拽是排序，不是「移动到这」
    expect(target.className).toContain('ring-1')

    fireEvent.drop(target)
    expect(onDrop).toHaveBeenCalledWith({ materialId: 21, fromCode: 'lt_10' }, { code: 'lt_4', index: -1 })
  })
})
