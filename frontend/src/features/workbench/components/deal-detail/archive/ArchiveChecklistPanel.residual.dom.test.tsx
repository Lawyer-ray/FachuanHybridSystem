// @vitest-environment jsdom
/**
 * 归档清单的两处**「手里的数据已经不是最新的」**的兜底
 * （`ArchiveChecklistPanel.dom.test.tsx` 未铺到的那半边）。
 *
 * 1. **拖拽中途清单被刷新、材料已经不在那一项里**：`handleDrop` 的排序分支靠
 *    `items.find(code).materials` 反查顺序。每一次写动作成功后都会 invalidate 清单
 *    （别的标签页也可能正在改同一个项目），所以「按下时还在、松手时已经没了」是
 *    真会发生的一格。此时反查不到材料（`indexOf` 给 -1）必须原地返回：照常往下算
 *    会拿一个空顺序去调 `reorder`，把一个已经被删掉的材料写回服务端。
 * 2. **确认删除之后，确认框必须自己收起**：`setPendingDelete(null)` 与 `a.remove()`
 *    是同一段里的两件事，漏掉前者会留下一个指向「已经删掉的那份材料」的对话框。
 *
 * 同一文件里还有三处半边分支在界面上走不到，已在 lane 报告里逐条写明，没有为它们
 * 编造断言：`items.find(...) ?? []`（落点 code 一定来自已渲染的项）、
 * `if (!it.template) return`（预览入口只长在模板项上）、`if (m) void a.remove(...)`
 * （确认框只在 `pendingDelete != null` 时挂载）。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  getArchiveChecklist: vi.fn(),
  getArchiveProducts: vi.fn(),
  getArchiveA4Report: vi.fn(),
  generateArchiveFolder: vi.fn(),
  deleteArchiveMaterial: vi.fn(),
  reorderArchiveMaterials: vi.fn(),
  moveArchiveMaterial: vi.fn(),
  getCaseMaterialMatchMap: vi.fn(),
  getLatestFolderScan: vi.fn(),
  listFolderScanSubfolders: vi.fn(),
}))
vi.mock('../../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../api')>()),
  ...api,
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

import { ArchiveChecklistPanel } from './ArchiveChecklistPanel'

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

/** 三项：模板项 / 已完成且有两份材料的合同项 / 必填但还缺的监督卡项（2/3、缺 1 项） */
function checklist() {
  return {
    archive_category: 'litigation',
    archive_category_label: '诉讼/仲裁',
    compact_archive: false,
    items: [
      item({ code: 'lt_1', name: '案卷封面', required: true, completed: true, source: 'template', template: 'case_cover' }),
      item({
        code: 'lt_4',
        name: '委托合同、风险告知书',
        required: true,
        completed: true,
        source: 'contract',
        materials: [MAT(11, '甲.pdf'), MAT(12, '乙.pdf')],
      }),
      item({ code: 'lt_19', name: '办案质量监督卡', required: true, completed: false, source: 'manual' }),
    ],
    completed_count: 2,
    total_count: 3,
    required_completed_count: 2,
    required_total_count: 3,
    completion_percentage: 67,
  }
}

/** 后台刷新后的形态：合同项（`checklist()` 里第 2 项）还在，但两份材料已经被别人删掉了 */
function checklistWithoutContractMaterials() {
  const base = checklist()
  return {
    ...base,
    items: base.items.map((entry, index) => (index === 1 ? { ...entry, materials: [], material_ids: [] } : entry)),
  }
}

const EMPTY_PRODUCTS = {
  has_folder: false,
  archive_dir: '',
  is_cloud: false,
  files: [],
  final_pdf_name: null,
  final_pdf_page_count: null,
  final_pdf_size_bytes: null,
  final_pdf_modified_at: null,
}

function wrap(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}

beforeEach(() => {
  vi.clearAllMocks()
  api.getArchiveChecklist.mockResolvedValue(checklist())
  api.getArchiveProducts.mockResolvedValue({ ...EMPTY_PRODUCTS })
  api.getArchiveA4Report.mockResolvedValue({ checked: 0, unreadable: 0, total_pages: 0, non_a4_pages: 0, non_a4: [] })
  api.generateArchiveFolder.mockResolvedValue({
    success: true,
    generated_docs: ['1-封面.pdf'],
    archive_dir: '/tmp/x',
    errors: [],
    warnings: [],
    a4_normalized_pages: 0,
  })
  api.deleteArchiveMaterial.mockResolvedValue(undefined)
  api.reorderArchiveMaterials.mockResolvedValue(undefined)
  api.moveArchiveMaterial.mockResolvedValue(undefined)
  api.getCaseMaterialMatchMap.mockResolvedValue({ summary: [], unmatched_case_materials: [] })
  api.getLatestFolderScan.mockResolvedValue({
    session_id: 's1',
    status: 'completed',
    progress: 100,
    current_file: '',
    summary: { total_files: 0, deduped_files: 0, classified_files: 0 },
    candidates: [],
    error_message: '',
    archive_category: 'litigation',
    archive_item_options: [],
    work_log_suggestions: [],
    ai_classify_result: {},
    case_info_extractions: [],
  })
  api.listFolderScanSubfolders.mockResolvedValue({ root_path: '/Volumes/卷宗/某项目', subfolders: [] })
})

describe('ArchiveChecklistPanel：拖拽中途清单被刷新', () => {
  it('松手时那份材料已不在本项里：原地返回，不拿空顺序去调 reorder / move', async () => {
    api.getArchiveChecklist.mockResolvedValueOnce(checklist()).mockResolvedValue(checklistWithoutContractMaterials())
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    const itemRow = screen.getByText('委托合同、风险告知书').closest('li') as HTMLElement
    const jia = screen.getByText('甲.pdf').closest('li') as HTMLElement
    // 手势：从「甲.pdf」拖到本项空白处（target = {code:lt_4, index:-1}）
    fireEvent.dragStart(jia)
    fireEvent.dragOver(itemRow)

    // 拖到一半，后台刷新把这一项的材料清空了（别的入口改过同一个项目）
    fireEvent.click(screen.getByRole('button', { name: '生成归档文件夹' }))
    await waitFor(() => expect(screen.queryByText('甲.pdf')).toBeNull())

    fireEvent.drop(itemRow)
    await act(async () => {})

    expect(api.reorderArchiveMaterials).not.toHaveBeenCalled()
    expect(api.moveArchiveMaterial).not.toHaveBeenCalled()
  })
})

describe('ArchiveChecklistPanel：确认删除后的收尾', () => {
  it('点「删除」后确认框自己收起（不留一个指向已删材料的对话框）', async () => {
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    fireEvent.click(screen.getByRole('button', { name: '删除 甲.pdf' }))
    expect(await screen.findByText('删除这份材料？')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '删除' }))
    await waitFor(() => expect(api.deleteArchiveMaterial).toHaveBeenCalledWith(448, 11))
    await waitFor(() => expect(screen.queryByText('删除这份材料？')).toBeNull())
  })
})
