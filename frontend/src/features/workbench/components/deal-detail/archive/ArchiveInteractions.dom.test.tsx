// @vitest-environment jsdom
/**
 * 归档清单的交互层：拖拽排序 / 跨项移动 / 清空材料 / 从合同文件夹同步。
 *
 * 这四条都是**真的会改数据**的动作（排序落库、材料换项、删光材料、批量导入），
 * 所以测试钉的是「调对了接口、带对了参数」，而不是像素。
 * 拖拽用 jsdom 的 dragStart / dragOver / drop 事件驱动——落点判定全在 React 状态里
 * （见 `archive-dnd.ts`），没有 DOM 测量，所以 jsdom 能真实复现一次手势。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  getArchiveChecklist: vi.fn(),
  reorderArchiveMaterials: vi.fn(),
  moveArchiveMaterial: vi.fn(),
  clearAllArchiveMaterials: vi.fn(),
  deleteArchiveMaterial: vi.fn(),
  learnArchiveRules: vi.fn(),
  openArchiveInOA: vi.fn(),
  generateArchiveFolder: vi.fn(),
  syncCaseMaterials: vi.fn(),
  scaleArchiveToA4: vi.fn(),
  toggleCompactArchive: vi.fn(),
  uploadArchiveItem: vi.fn(),
  confirmArchive: vi.fn(),
  // 文件夹扫描
  getLatestFolderScan: vi.fn(),
  listFolderScanSubfolders: vi.fn(),
  startFolderScan: vi.fn(),
  getFolderScanStatus: vi.fn(),
  aiClassifyFolderScan: vi.fn(),
  confirmFolderScanImport: vi.fn(),
  clearFolderScanSessions: vi.fn(),
  getArchiveTemplatePreview: vi.fn(),
  getArchiveOverrides: vi.fn(),
  saveArchiveOverrides: vi.fn(),
  deleteArchiveOverrides: vi.fn(),
}))
vi.mock('../../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../api')>()),
  ...api,
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

import { ArchiveChecklistPanel } from './ArchiveChecklistPanel'
import { ArchiveWorkbenchDialog } from './ArchiveWorkbenchDialog'
import { ArchiveFolderSyncDialog } from './ArchiveFolderSyncDialog'

function wrap(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}

const MAT = (id: number, name: string) => ({
  id,
  original_filename: name,
  category: 'archive_upload',
  source: 'manual',
  source_label: '手动上传',
  order: 0,
})

function item(over: Record<string, unknown>) {
  return { template: null, auto_detect: null, material_ids: [], materials: [], has_case_material: false, ...over }
}

/** 两个清单项，各自挂着可拖的材料 */
function checklist() {
  return {
    archive_category: 'litigation',
    archive_category_label: '诉讼/仲裁',
    compact_archive: false,
    items: [
      item({
        code: 'lt_4',
        name: '委托合同、风险告知书',
        required: true,
        completed: true,
        source: 'contract',
        materials: [MAT(11, '甲.pdf'), MAT(12, '乙.pdf')],
      }),
      item({
        code: 'lt_10',
        name: '证据材料',
        required: true,
        completed: true,
        source: 'case',
        materials: [MAT(21, '丙.pdf')],
      }),
    ],
    completed_count: 2,
    total_count: 2,
    required_completed_count: 2,
    required_total_count: 2,
    completion_percentage: 100,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  api.getArchiveChecklist.mockResolvedValue(checklist())
  api.reorderArchiveMaterials.mockResolvedValue(undefined)
  api.moveArchiveMaterial.mockResolvedValue(undefined)
  api.clearAllArchiveMaterials.mockResolvedValue({ deleted_count: 3 })
})

describe('归档清单交互', () => {
  it('拖到同项内另一位 → 按新顺序落库（乐观更新 + 调 reorder）', async () => {
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} />)
    await screen.findByText('诉讼/仲裁')
    fireEvent.click(screen.getByRole('button', { name: /清单 2/ }))

    const b = screen.getByText('乙.pdf').closest('li') as HTMLElement
    const a = screen.getByText('甲.pdf').closest('li') as HTMLElement
    // 把「乙」拖到「甲」的位置（index 0）
    fireEvent.dragStart(b)
    fireEvent.dragOver(a)
    fireEvent.drop(a)

    await waitFor(() =>
      expect(api.reorderArchiveMaterials).toHaveBeenCalledWith(448, { lt_4: [12, 11] }),
    )
    // 跨项接口不该被顺带调用
    expect(api.moveArchiveMaterial).not.toHaveBeenCalled()
  })

  it('拖到另一项上 → 调 move（材料换清单项）', async () => {
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} />)
    await screen.findByText('诉讼/仲裁')
    fireEvent.click(screen.getByRole('button', { name: /清单 2/ }))

    const b = screen.getByText('乙.pdf').closest('li') as HTMLElement
    const targetItem = screen.getByText('证据材料').closest('li') as HTMLElement
    fireEvent.dragStart(b)
    fireEvent.dragOver(targetItem)
    fireEvent.drop(targetItem)

    await waitFor(() => expect(api.moveArchiveMaterial).toHaveBeenCalledWith(448, 12, 'lt_10'))
    expect(api.reorderArchiveMaterials).not.toHaveBeenCalled()
  })

  it('清空材料：先确认弹窗，确认后才删', async () => {
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} />)
    await screen.findByText('诉讼/仲裁')
    fireEvent.click(screen.getByRole('button', { name: /清单 2/ }))

    // 「清空材料」收在工具栏的「更多」菜单里（七连排太挤，破坏性动作也不该常驻）
    fireEvent.pointerDown(screen.getByRole('button', { name: '更多归档动作' }))
    fireEvent.click(await screen.findByRole('menuitem', { name: /清空全部材料/ }))
    // 只是打开确认框，还没删
    expect(await screen.findByText(/清空本项目的全部归档材料/)).toBeTruthy()
    expect(api.clearAllArchiveMaterials).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: '清空全部' }))
    await waitFor(() => expect(api.clearAllArchiveMaterials).toHaveBeenCalledWith(448))
  })

  it('从合同文件夹同步：开始扫描后列出候选，勾选后按清单项导入', async () => {
    api.listFolderScanSubfolders.mockResolvedValue({ root_path: '/Volumes/卷宗/某项目', subfolders: [] })
    api.getLatestFolderScan.mockResolvedValue({
      session_id: 's1',
      status: 'completed',
      progress: 100,
      current_file: '',
      summary: { total_files: 2, deduped_files: 2, classified_files: 1 },
      candidates: [
        {
          source_path: '/a/委托合同.pdf',
          filename: '委托合同.pdf',
          file_size: 2048,
          modified_at: '',
          base_name: '委托合同',
          version_token: '',
          extract_method: '',
          text_excerpt: '',
          suggested_category: 'archive_document',
          confidence: 0.9,
          reason: '文件名匹配',
          selected: true,
          archive_item_code: 'lt_4',
          archive_item_name: '委托合同、风险告知书',
          is_docx: false,
          skip_reason: '',
          already_imported: false,
          classified_by: 'rule',
        },
        {
          source_path: '/a/庭审笔录.pdf',
          filename: '庭审笔录.pdf',
          file_size: 1024,
          modified_at: '',
          base_name: '庭审笔录',
          version_token: '',
          extract_method: '',
          text_excerpt: '',
          suggested_category: 'archive_document',
          confidence: 0.2,
          reason: '',
          selected: true,
          archive_item_code: '',
          archive_item_name: '',
          is_docx: false,
          skip_reason: '',
          already_imported: false,
          classified_by: '',
        },
      ],
      error_message: '',
      archive_category: 'litigation',
      archive_item_options: [{ code: 'lt_4', name: '委托合同、风险告知书' }],
      work_log_suggestions: [],
      ai_classify_result: {},
      case_info_extractions: [],
    })
    api.confirmFolderScanImport.mockResolvedValue({ session_id: 's1', status: 'imported', imported_count: 1 })

    wrap(<ArchiveFolderSyncDialog open onOpenChange={vi.fn()} contractId={448} />)

    expect(await screen.findByText('委托合同.pdf')).toBeTruthy()
    expect(screen.getByText('/Volumes/卷宗/某项目')).toBeTruthy()

    // 取消第二条的勾选：只剩「委托合同.pdf」会被导入（弹窗内只有候选两行 checkbox）
    const boxes = screen.getAllByRole('checkbox')
    expect(boxes).toHaveLength(2)
    fireEvent.click(boxes[1]!)
    fireEvent.click(screen.getByRole('button', { name: /导入 1 项/ }))

    await waitFor(() => expect(api.confirmFolderScanImport).toHaveBeenCalled())
    // 第三个入参才是 items（contractId, sessionId, items, workLogs）
    const call = api.confirmFolderScanImport.mock.calls[0] as unknown[] | undefined
    const items = (call?.[2] ?? []) as Record<string, unknown>[]
    expect(items).toHaveLength(2) // 全量提交，未选中的 selected=false
    expect(items[0]).toMatchObject({ source_path: '/a/委托合同.pdf', selected: true, archive_item_code: 'lt_4' })
    expect(items[1]).toMatchObject({ source_path: '/a/庭审笔录.pdf', selected: false })
  })

  it('工作台点模板项预览：右栏主从切换，只有一层弹窗（不再 modal-on-modal）', async () => {
    // 这个用例要看模板项那行（⚡ + 替换词预览），所以单独给一份带模板项的清单
    api.getArchiveChecklist.mockResolvedValue({
      ...checklist(),
      items: [
        item({ code: 'lt_1', name: '案卷封面', required: true, completed: true, template: 'case_cover', source: 'template' }),
        ...checklist().items,
      ],
      total_count: 3,
      completed_count: 3,
    })
    api.getArchiveTemplatePreview.mockResolvedValue({
      success: true,
      data: [{ key: '案由', value: '合同纠纷', status: 'ok' }],
      has_overrides: false,
    })

    wrap(<ArchiveWorkbenchDialog open onOpenChange={vi.fn()} contractId={448} onArchived={vi.fn()} />)
    await screen.findByText('诉讼/仲裁')

    // 工作台自己就是一层 dialog
    expect(screen.getAllByRole('dialog')).toHaveLength(1)

    // 点模板项的眼睛 → 右栏换成替换词预览，**不叠第二个 dialog**
    fireEvent.click(screen.getByRole('button', { name: /预览替换词/ }))

    expect(await screen.findByText(/替换词预览/)).toBeTruthy()
    expect(screen.getAllByRole('dialog')).toHaveLength(1)
    expect(api.getArchiveTemplatePreview).toHaveBeenCalledWith(448, 'case_cover')

    // 「收起预览」把右栏收回去：内容在 300ms 的收起动画结束后才卸载（动画期间继续渲染，
    // 否则会出现「内容瞬间消失、框再慢慢收窄」的抖动）——所以这里等它真的卸载
    fireEvent.click(screen.getByRole('button', { name: /收起预览/ }))
    await waitFor(() => expect(screen.queryByText(/替换词预览/)).toBeNull())
    expect(screen.getAllByRole('dialog')).toHaveLength(1)
  })
})
