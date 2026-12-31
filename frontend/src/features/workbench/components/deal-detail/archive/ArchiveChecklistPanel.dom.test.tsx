// @vitest-environment jsdom
/**
 * 归档检查清单的整体形态（`ArchiveChecklistPanel`）：准入、精简视图、折叠、逐项动作。
 *
 * 这一屏是「能不能把这个项目归档」的唯一判据，所以断言全部落在**会改数据或会拦动作**
 * 的地方，不只落在像素上：
 *
 * 1. **「确认归档」只认服务端数据**：缺一项必填就禁用，缺项名单挂在 title 上。
 *    归档不可逆（连带把名下在办案件结案），不能靠一句 toast 拦。
 * 2. **精简视图只改「看得见多少」**：`compact_archive` 打开后未完成的非模板项被滤掉，
 *    但统计口径（n/m）与准入判定不跟着变——后端剔的、前端滤的必须是同一套判据。
 * 3. **默认收起**：抽屉 520px、清单 12~20 项，所以要留一条摘要 + 常驻底栏，
 *    展开才出工具栏；工作台（`wide`）反过来——始终展开且不再多摆一颗「清单 N」。
 * 4. **写动作都先落到「谁在跑」**：上传要按点中的那一项（`pendingCode`）落到 `upload:<code>`，
 *    删除材料要走确认弹窗而不是 `window.confirm`。
 * 5. **拖拽排序是乐观更新**：松手立刻按新顺序画，落库失败要回滚成服务端顺序
 *    （否则界面会停在一个后端根本没有的顺序上）。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  getArchiveChecklist: vi.fn(),
  // 归档产物（读盘）+ A4 体检：不 mock 就会真的去 fetch——jsdom 里没有后端
  getArchiveProducts: vi.fn(),
  getArchiveA4Report: vi.fn(),
  generateArchiveFolder: vi.fn(),
  syncCaseMaterials: vi.fn(),
  resetAndResyncCaseMaterials: vi.fn(),
  scaleArchiveToA4: vi.fn(),
  toggleCompactArchive: vi.fn(),
  uploadArchiveItem: vi.fn(),
  deleteArchiveMaterial: vi.fn(),
  clearAllArchiveMaterials: vi.fn(),
  reorderArchiveMaterials: vi.fn(),
  moveArchiveMaterial: vi.fn(),
  learnArchiveRules: vi.fn(),
  exportArchiveRulesCode: vi.fn(),
  openArchiveInOA: vi.fn(),
  startArchiveTakeover: vi.fn(),
  startStampTakeover: vi.fn(),
  detectSupervisionCard: vi.fn(),
  generateArchiveItemDoc: vi.fn(),
  generateWorkLogContent: vi.fn(),
  confirmArchive: vi.fn(),
  // OA 提交链路
  applyArchive: vi.fn(),
  getArchiveSession: vi.fn(),
  getCaseMaterialMatchMap: vi.fn(),
  // 文件夹扫描（内置同步弹窗一打开就会拉）
  getLatestFolderScan: vi.fn(),
  listFolderScanSubfolders: vi.fn(),
  startFolderScan: vi.fn(),
  aiClassifyFolderScan: vi.fn(),
  confirmFolderScanImport: vi.fn(),
  clearFolderScanSessions: vi.fn(),
  // 模板替换词预览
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

/**
 * 三项的现实形态：一个模板项（永远算完成）、一个已完成的合同项（两份材料）、
 * 一个必填但还缺的监督卡项——于是 2/3、必需项 2/3、缺 1 项才能归档。
 */
function checklist(over: Record<string, unknown> = {}) {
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
    ...over,
  }
}

/** 全部必填齐备的形态（可以归档） */
function completeChecklist() {
  const base = checklist()
  return {
    ...base,
    items: base.items.map((i) => ({ ...i, completed: true })),
    completed_count: 3,
    required_completed_count: 3,
    completion_percentage: 100,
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

/** 展开抽屉形态的清单（默认收起，工具栏要点「清单 N」才出来） */
async function expandDrawer() {
  fireEvent.click(await screen.findByRole('button', { name: /清单 3/ }))
}

/** 材料行的顺序（乐观排序 / 回滚都靠它观察） */
function materialOrder() {
  return screen
    .getAllByRole('button', { name: /^预览 .*\.pdf$/ })
    .map((b) => b.getAttribute('aria-label'))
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
  api.toggleCompactArchive.mockResolvedValue({ compact_archive: true })
  api.uploadArchiveItem.mockResolvedValue({ success: true, material_id: 99 })
  api.deleteArchiveMaterial.mockResolvedValue(undefined)
  api.reorderArchiveMaterials.mockResolvedValue(undefined)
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
  api.getArchiveTemplatePreview.mockResolvedValue({ success: true, data: [], has_overrides: false })
  api.syncCaseMaterials.mockResolvedValue({ message: '', synced_count: 0 })
  api.resetAndResyncCaseMaterials.mockResolvedValue({ message: '', synced_count: 0 })
  api.scaleArchiveToA4.mockResolvedValue({ message: '', scaled_count: 0 })
  api.learnArchiveRules.mockResolvedValue({ success: true, message: '', learned: 0, updated: 0, skipped: 0 })
  api.exportArchiveRulesCode.mockResolvedValue({
    success: true,
    message: '',
    rule_count: 0,
    category_count: 0,
    path: null,
  })
  api.startArchiveTakeover.mockResolvedValue({ session_id: 's-open', status: 'running', url: 'https://ims.jtn.com/projclose/x' })
  api.getCaseMaterialMatchMap.mockResolvedValue({ summary: [], unmatched_case_materials: [] })
})

/** 盘上已经有一份 19 页整卷（＝演示库 project 8 的真实形态） */
const WITH_FINAL_PDF = {
  has_folder: true,
  archive_dir: '/media/demo/归档文件夹',
  is_cloud: false,
  files: [
    {
      name: '5-Final案卷材料（甲）_20261203.pdf',
      size_bytes: 1035844,
      is_final_pdf: true,
      modified_at: '2026-12-03T12:50:00+08:00',
    },
  ],
  final_pdf_name: '5-Final案卷材料（甲）_20261203.pdf',
  final_pdf_page_count: 19,
  final_pdf_size_bytes: 1035844,
  final_pdf_modified_at: '2026-12-03T12:50:00+08:00',
}

describe('读取状态：别把「还没读到」和「真的没有」混成一句', () => {
  it('还在读 → 「读取中…」，不渲染清单本体也不给准入结论', async () => {
    api.getArchiveChecklist.mockReturnValue(new Promise(() => {}))
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} />)
    expect(await screen.findByText('读取中…')).toBeTruthy()
    expect(screen.queryByText('诉讼/仲裁')).toBeNull()
    // 还没读到就是「不够归档」：底栏按钮在但禁用，不能先给一个可点的结论
    expect((screen.getByRole('button', { name: '确认归档' }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('读失败 → 说清失败并给「重试」，重试真的重发一次', async () => {
    api.getArchiveChecklist.mockRejectedValueOnce(new Error('boom'))
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} />)

    const retry = await screen.findByRole('button', { name: '重试' })
    expect(screen.getByText(/归档清单读取失败/)).toBeTruthy()
    expect(api.getArchiveChecklist).toHaveBeenCalledTimes(1)

    fireEvent.click(retry)
    // 重试成功后才出分类标签与清单（失败态不能自己变成「齐备」）
    expect(await screen.findByText('诉讼/仲裁')).toBeTruthy()
    expect(api.getArchiveChecklist).toHaveBeenCalledTimes(2)
  })
})

describe('抬头：进度口径照 admin，缺项名单进 title', () => {
  it('分类标签 + n/m + 必需项口径，缺项名单挂在 title 上而不是再占一行', async () => {
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} />)
    await screen.findByText('诉讼/仲裁')

    expect(screen.getByText('2/3')).toBeTruthy()
    expect(screen.getByText('（必需项: 2/3）')).toBeTruthy()
    expect(screen.getByText('2/3').getAttribute('title')).toBe('还缺：办案质量监督卡')
  })

  it('必填齐备时 title 换成「必填项已齐备」', async () => {
    api.getArchiveChecklist.mockResolvedValue(completeChecklist())
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} />)
    await screen.findByText('诉讼/仲裁')
    expect(screen.getByText('3/3').getAttribute('title')).toBe('必填项已齐备')
  })
})

describe('折叠形态：抽屉默认收起，底栏常驻', () => {
  it('收起时给「清单 N」+ 底栏准入，工具栏不在（点一下才展开）', async () => {
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} />)
    await screen.findByText('诉讼/仲裁')

    expect(screen.getByRole('button', { name: /清单 3/ })).toBeTruthy()
    expect(screen.getByText('还差 1 项必填才能归档')).toBeTruthy()
    expect(screen.queryByRole('button', { name: '生成归档文件夹' })).toBeNull()

    const confirm = screen.getByRole('button', { name: '确认归档' }) as HTMLButtonElement
    expect(confirm.disabled).toBe(true)
    expect(confirm.getAttribute('title')).toBe('必填案卷还缺 1 项：办案质量监督卡')
  })

  it('展开后工具栏出现、底栏消失（两处各摆一颗「确认归档」只会让人犹豫点哪个）', async () => {
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} />)
    await expandDrawer()

    expect(screen.getByRole('button', { name: '生成归档文件夹' })).toBeTruthy()
    expect(screen.queryByText('还差 1 项必填才能归档')).toBeNull()
    expect(screen.getByRole('button', { name: '确认归档' })).toBeTruthy()

    // 收回去：底栏与「清单 N」都回来
    fireEvent.click(screen.getByRole('button', { name: '收起' }))
    expect(screen.getByText('还差 1 项必填才能归档')).toBeTruthy()
    expect(screen.queryByRole('button', { name: '生成归档文件夹' })).toBeNull()
  })

  it('必填齐备时工具栏那颗「确认归档」可点，且不再挂缺项提示', async () => {
    api.getArchiveChecklist.mockResolvedValue(completeChecklist())
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    const confirm = screen.getByRole('button', { name: '确认归档' }) as HTMLButtonElement
    expect(confirm.disabled).toBe(false)
    expect(confirm.closest('span')?.getAttribute('title')).toBe('确认归档这个项目（不可逆）')
  })

  it('必填齐备 → 底栏写成「可以归档」且按钮可点，点开确认弹窗（不是直接归档）', async () => {
    api.getArchiveChecklist.mockResolvedValue(completeChecklist())
    const onArchived = vi.fn()
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={onArchived} />)
    await screen.findByText('诉讼/仲裁')

    expect(screen.getByText('必填案卷齐备，可以归档')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '确认归档' }))

    expect(await screen.findByText('确认归档这个项目？')).toBeTruthy()
    // 只是打开弹窗，此时一行都没写
    expect(api.confirmArchive).not.toHaveBeenCalled()
    expect(onArchived).not.toHaveBeenCalled()
  })
})

describe('工作台形态（wide）：始终展开，不再多摆一颗「清单 N」', () => {
  it('没有折叠按钮也没有底栏，工具栏与清单直接就在', async () => {
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    expect(screen.queryByRole('button', { name: /清单 3/ })).toBeNull()
    expect(screen.queryByText(/还差 1 项必填才能归档/)).toBeNull()
    expect(screen.getByRole('button', { name: '生成归档文件夹' })).toBeTruthy()
    // 缺项时工具栏那颗「确认归档」仍禁用（工作台形态也不能绕过准入）
    expect((screen.getByRole('button', { name: '确认归档' }) as HTMLButtonElement).disabled).toBe(true)
  })
})

describe('精简视图：只改「看得见多少」，不改统计与准入', () => {
  it('compact_archive 打开后未完成的非模板项被滤掉，n/m 与缺项口径不跟着变', async () => {
    api.getArchiveChecklist.mockResolvedValue(checklist({ compact_archive: true }))
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    // 模板项与已完成项留下，缺的监督卡被滤掉
    expect(screen.getByText('案卷封面')).toBeTruthy()
    expect(screen.getByText('委托合同、风险告知书')).toBeTruthy()
    expect(screen.queryByText('办案质量监督卡')).toBeNull()
    // 统计口径仍是服务端全量的 2/3（精简视图不改判定，否则会假装齐备）
    expect(screen.getByText('2/3')).toBeTruthy()
    expect((screen.getByRole('button', { name: '确认归档' }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('筛按钮是 aria-pressed 开关，点它调后端切换（切完由重拉决定看到什么）', async () => {
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    // 它只有图标（aria-hidden），可读入口是 title；未开启时 title 是「精简视图：…」
    const toggle = screen.getByTitle('精简视图：只显示模板项与已完成项')
    expect(toggle.getAttribute('aria-pressed')).toBe('false')

    fireEvent.click(toggle)
    await waitFor(() => expect(api.toggleCompactArchive).toHaveBeenCalledWith(448))
  })

  it('当前是精简视图时按钮为按下态（否则用户不知道自己现在只看到一部分）', async () => {
    api.getArchiveChecklist.mockResolvedValue(checklist({ compact_archive: true }))
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    const toggle = screen.getByTitle('当前只显示模板项与已完成项（点一下显示全部）')
    expect(toggle.getAttribute('aria-pressed')).toBe('true')
  })

  it('切换在跑时筛按钮禁用（同一时间只跑一件事）', async () => {
    api.toggleCompactArchive.mockReturnValue(new Promise(() => {}))
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    fireEvent.click(screen.getByTitle('精简视图：只显示模板项与已完成项'))
    // 切换中按钮转禁用（不刷新就会有一个「已按下」的假象）
    await waitFor(() =>
      expect((screen.getByTitle('精简视图：只显示模板项与已完成项') as HTMLButtonElement).disabled).toBe(true),
    )
  })
})

describe('逐项动作落到正确的清单项上', () => {
  it('点某项的上传 → 选中的文件挂到**那一项**（pendingCode 不能串到别项）', async () => {
    const { container } = wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    // 只有「委托合同、风险告知书」这一项不是模板项，所以它上传两次来验证 code
    const itemRow = screen.getByText('委托合同、风险告知书').closest('li') as HTMLElement
    fireEvent.click(within(itemRow).getByRole('button', { name: '上传文件到这一项' }))

    // 隐藏的文件 input 没有 role / 文案，只能按类型取（它服务所有行，是刻意的单例）
    const input = container.querySelector('input[type="file"]') as HTMLInputElement
    const files = [new File(['a'], 'a.pdf'), new File(['b'], 'b.pdf')]
    fireEvent.change(input, { target: { files } })

    await waitFor(() => expect(api.uploadArchiveItem).toHaveBeenCalledTimes(2))
    expect(api.uploadArchiveItem.mock.calls.map((c) => [c[0], c[1], (c[2] as File).name])).toEqual([
      [448, 'lt_4', 'a.pdf'],
      [448, 'lt_4', 'b.pdf'],
    ])
    // 选完就清空，避免同一批文件被下一次点击重复上传
    expect(input.value).toBe('')
  })

  it('没点任何一行就选文件 → 不猜是哪一项，一份都不传', async () => {
    const { container } = wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    const input = container.querySelector('input[type="file"]') as HTMLInputElement
    fireEvent.change(input, { target: { files: [new File(['a'], 'a.pdf')] } })

    await waitFor(() => expect(input.value).toBe(''))
    expect(api.uploadArchiveItem).not.toHaveBeenCalled()
  })

  it('选了空（取消文件对话框）→ 不把「0 个文件」当成一次上传', async () => {
    const { container } = wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    const itemRow = screen.getByText('委托合同、风险告知书').closest('li') as HTMLElement
    fireEvent.click(within(itemRow).getByRole('button', { name: '上传文件到这一项' }))

    const input = container.querySelector('input[type="file"]') as HTMLInputElement
    fireEvent.change(input, { target: { files: null } })

    await waitFor(() => expect(input.value).toBe(''))
    expect(api.uploadArchiveItem).not.toHaveBeenCalled()
  })

  it('删除材料走确认弹窗：先问「删除这份材料？」，确认后才调删除', async () => {
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    fireEvent.click(screen.getByRole('button', { name: '删除 甲.pdf' }))
    expect(await screen.findByText('删除这份材料？')).toBeTruthy()
    expect(screen.getByText(/「甲\.pdf」会连同磁盘文件一起删除/)).toBeTruthy()
    expect(api.deleteArchiveMaterial).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: '删除' }))
    await waitFor(() => expect(api.deleteArchiveMaterial).toHaveBeenCalledWith(448, 11))
  })

  it('生成归档文件夹：点一次只发一次请求', async () => {
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    fireEvent.click(screen.getByRole('button', { name: '生成归档文件夹' }))
    await waitFor(() => expect(api.generateArchiveFolder).toHaveBeenCalledWith(448))
    expect(api.generateArchiveFolder).toHaveBeenCalledTimes(1)
  })
})

describe('拖拽排序：乐观更新，落库失败要回滚', () => {
  it('同项内拖到第一位 → 松手立刻按新顺序画，并提交 [12, 11]', async () => {
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')
    expect(materialOrder()).toEqual(['预览 甲.pdf', '预览 乙.pdf'])

    const yi = screen.getByText('乙.pdf').closest('li') as HTMLElement
    const jia = screen.getByText('甲.pdf').closest('li') as HTMLElement
    fireEvent.dragStart(yi)
    fireEvent.dragOver(jia)
    fireEvent.drop(jia)

    // 乐观：按新顺序画，不等服务端
    expect(materialOrder()).toEqual(['预览 乙.pdf', '预览 甲.pdf'])
    await waitFor(() => expect(api.reorderArchiveMaterials).toHaveBeenCalledWith(448, { lt_4: [12, 11] }))
  })

  it('落库失败 → 顺序回滚成服务端那份（界面不许停在一个后端没有的顺序上）', async () => {
    api.reorderArchiveMaterials.mockRejectedValue(new Error('boom'))
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    const yi = screen.getByText('乙.pdf').closest('li') as HTMLElement
    const jia = screen.getByText('甲.pdf').closest('li') as HTMLElement
    fireEvent.dragStart(yi)
    fireEvent.dragOver(jia)
    fireEvent.drop(jia)

    expect(materialOrder()).toEqual(['预览 乙.pdf', '预览 甲.pdf'])
    await waitFor(() => expect(materialOrder()).toEqual(['预览 甲.pdf', '预览 乙.pdf']))
  })

  it('拖到本项的空白处 → 追加到末尾（index:-1 不是「第 -1 位」）', async () => {
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    const jia = screen.getByText('甲.pdf').closest('li') as HTMLElement
    // 清单项外壳（落点 = 整行；材料行会 stopPropagation，所以这里点行的标题区）
    const itemRow = screen.getByText('委托合同、风险告知书').closest('li') as HTMLElement
    fireEvent.dragStart(jia)
    fireEvent.dragOver(itemRow)
    fireEvent.drop(itemRow)

    // 拖到自己的项上也当成排序：甲从第 0 位挪到最后（而不是变成「第 -1 位」）
    expect(materialOrder()).toEqual(['预览 乙.pdf', '预览 甲.pdf'])
    await waitFor(() => expect(api.reorderArchiveMaterials).toHaveBeenCalledWith(448, { lt_4: [12, 11] }))
  })

  it('拖到另一项上 → 调 move（材料换清单项），不是 reorder', async () => {
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    const jia = screen.getByText('甲.pdf').closest('li') as HTMLElement
    const otherItem = screen.getByText('办案质量监督卡').closest('li') as HTMLElement
    fireEvent.dragStart(jia)
    fireEvent.dragOver(otherItem)
    fireEvent.drop(otherItem)

    await waitFor(() => expect(api.moveArchiveMaterial).toHaveBeenCalledWith(448, 11, 'lt_19'))
    expect(api.reorderArchiveMaterials).not.toHaveBeenCalled()
  })

  it('拖到它自己原来的位置 → 不提交（拖了一下又放下不该产生一次写请求）', async () => {
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    const jia = screen.getByText('甲.pdf').closest('li') as HTMLElement
    const yi = screen.getByText('乙.pdf').closest('li') as HTMLElement
    // 甲在 index 0，落到乙所在位置（index 1）换算回来仍是 0 → 顺序没变
    fireEvent.dragStart(jia)
    fireEvent.dragOver(yi)
    fireEvent.drop(yi)

    await waitFor(() => expect(api.reorderArchiveMaterials).not.toHaveBeenCalled())
    expect(materialOrder()).toEqual(['预览 甲.pdf', '预览 乙.pdf'])
  })

  it('触屏排序：点「下移」把甲移到乙后面（与拖拽同一条 reorder 路径）', async () => {
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    fireEvent.click(screen.getByRole('button', { name: '下移 甲.pdf' }))
    expect(materialOrder()).toEqual(['预览 乙.pdf', '预览 甲.pdf'])
    await waitFor(() => expect(api.reorderArchiveMaterials).toHaveBeenCalledWith(448, { lt_4: [12, 11] }))
  })

  it('触屏排序：端点按钮禁用（第一行上移、最后一行下移），不产生写请求', async () => {
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    const up = screen.getByRole('button', { name: '上移 甲.pdf' }) as HTMLButtonElement
    const down = screen.getByRole('button', { name: '下移 乙.pdf' }) as HTMLButtonElement
    expect(up.disabled).toBe(true)
    expect(down.disabled).toBe(true)
    fireEvent.click(up)
    fireEvent.click(down)
    await waitFor(() => expect(api.reorderArchiveMaterials).not.toHaveBeenCalled())
  })
})

describe('外层接管预览与同步（工作台主从）：传了回调就不许再挂第二层弹窗', () => {
  it('传了 onPreviewTemplate → 点模板项的眼睛只回调外层，不自己拉预览接口', async () => {
    const onPreviewTemplate = vi.fn()
    wrap(
      <ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide onPreviewTemplate={onPreviewTemplate} />,
    )
    await screen.findByText('诉讼/仲裁')

    fireEvent.click(screen.getByRole('button', { name: /预览替换词/ }))
    expect(onPreviewTemplate).toHaveBeenCalledWith({ name: '案卷封面', template: 'case_cover' })
    expect(api.getArchiveTemplatePreview).not.toHaveBeenCalled()
  })

  it('没传（抽屉形态）→ 自己开替换词预览弹窗', async () => {
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    fireEvent.click(screen.getByRole('button', { name: /预览替换词/ }))
    await waitFor(() => expect(api.getArchiveTemplatePreview).toHaveBeenCalledWith(448, 'case_cover'))

    // 关掉后要把「正在看哪一项」也清掉，否则下次点别的模板项会先闪上一个的面板
    fireEvent.click(await screen.findByRole('button', { name: 'Close' }))
    await waitFor(() => expect(screen.queryByText(/替换词预览/)).toBeNull())
  })

  it('传了 onRequestSync → 点「从合同文件夹同步」只回调外层（不打开内置弹窗）', async () => {
    const onRequestSync = vi.fn()
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide onRequestSync={onRequestSync} />)
    await screen.findByText('诉讼/仲裁')

    fireEvent.click(screen.getByRole('button', { name: '从合同文件夹同步' }))
    expect(onRequestSync).toHaveBeenCalledTimes(1)
    expect(api.getLatestFolderScan).not.toHaveBeenCalled()
  })

  it('没传 → 自己打开内置的扫描同步弹窗（这会真的去拉上一次的扫描结果）', async () => {
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    fireEvent.click(screen.getByRole('button', { name: '从合同文件夹同步' }))
    await waitFor(() => expect(api.getLatestFolderScan).toHaveBeenCalledWith(448))
  })
})

describe('「⋯」里的批量动作：每颗按钮打到自己的接口', () => {
  /** 打开「⋯」菜单：radix 的触发器只认 pointerdown */
  async function openMenu() {
    fireEvent.pointerDown(screen.getByRole('button', { name: '更多归档动作' }))
    return screen.findByRole('menu')
  }

  it('七个「偶尔补一次」的动作各自只发自己那条请求（菜单项的 onSelect 不能串线）', async () => {
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    const cases: [RegExp, () => void][] = [
      [/直接同步案件材料/, () => expect(api.syncCaseMaterials).toHaveBeenCalledWith(448)],
      [/重置并重新同步/, () => expect(api.resetAndResyncCaseMaterials).toHaveBeenCalledWith(448)],
      [/A4 缩放/, () => expect(api.scaleArchiveToA4).toHaveBeenCalledWith(448)],
      [/学习分类规则/, () => expect(api.learnArchiveRules).toHaveBeenCalled()],
      [/导出分类规则/, () => expect(api.exportArchiveRulesCode).toHaveBeenCalled()],
      [/打开 OA 归档页/, () => expect(api.startArchiveTakeover).toHaveBeenCalledWith(448)],
    ]
    for (const [name, check] of cases) {
      // 点一下菜单就关了，每一项都要重开一次「⋯」
      if (!screen.queryByRole('menu')) await openMenu()
      fireEvent.click(screen.getByRole('menuitem', { name }))
      // run() 里 ``await fn()`` 之前就是同步调用接口的，所以点完当场就能断言
      check()
      // 菜单关闭后 Radix 在下一个宏任务才把焦点还给触发器（FocusScope 的
      // unmount 焦点还原）。菜单现在是 non-modal（见 dropdown-menu.tsx：不再锁
      // body 滚动），「焦点回到触发器」会被 DismissableLayer 当成 focusOutside
      // 而收起菜单；同步紧接着重开会先弹出菜单、再被这一下焦点还原关掉。
      // 等一拍再重开，与真实点击节奏一致（同一个事件循环里点两次不是真人操作）。
      await new Promise((r) => setTimeout(r, 0))
    }
  })

  it('「同步案件材料…（先看映射）」先开映射预览，不自作主张开始写', async () => {
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    await openMenu()
    fireEvent.click(screen.getByRole('menuitem', { name: /先看映射/ }))

    // 弹窗打开才拉映射（enabled: open）；同步本身此时一次都没跑
    await waitFor(() => expect(api.getCaseMaterialMatchMap).toHaveBeenCalledWith(448))
    expect(api.syncCaseMaterials).not.toHaveBeenCalled()
  })
})

describe('产物与 OA 提交：把 Final PDF 的绝对路径交给 OA 链路', () => {
  it('提交归档到 OA → 只传整卷的磁盘路径（不是下载链接），拿不到会话就如实说', async () => {
    api.getArchiveProducts.mockResolvedValue({ ...WITH_FINAL_PDF })
    // 后端没给会话 id：不假装成功，把它的状态原样落进「已结束」
    api.applyArchive.mockResolvedValue({
      id: null,
      oa_case_number: '',
      file_paths: [],
      status: 'pending',
      error_message: '',
      created_at: '2026-12-03T12:51:00',
    })

    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    fireEvent.click(await screen.findByRole('button', { name: '提交归档到 OA' }))
    await waitFor(() =>
      expect(api.applyArchive).toHaveBeenCalledWith(['/media/demo/归档文件夹/5-Final案卷材料（甲）_20261203.pdf']),
    )
    expect(await screen.findByText('会话排队中')).toBeTruthy()
  })
})

describe('破坏性动作：都要先过确认弹窗', () => {
  it('清空全部材料：菜单入口 → 确认框 → 才整批删', async () => {
    api.clearAllArchiveMaterials.mockResolvedValue({ deleted_count: 3 })
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    fireEvent.pointerDown(screen.getByRole('button', { name: '更多归档动作' }))
    fireEvent.click(await screen.findByRole('menuitem', { name: /清空全部材料/ }))
    expect(await screen.findByText(/清空本项目的全部归档材料/)).toBeTruthy()
    expect(api.clearAllArchiveMaterials).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: '清空全部' }))
    await waitFor(() => expect(api.clearAllArchiveMaterials).toHaveBeenCalledWith(448))
  })

  it('确认归档走 /archive/confirm（连带把案件结案），成功后通知父级关闭', async () => {
    api.getArchiveChecklist.mockResolvedValue(completeChecklist())
    api.confirmArchive.mockResolvedValue({ success: true, message: '' })
    const onArchived = vi.fn()
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={onArchived} wide />)
    await screen.findByText('诉讼/仲裁')

    fireEvent.click(screen.getByRole('button', { name: '确认归档' }))
    const dialog = await screen.findByRole('alertdialog')
    fireEvent.click(within(dialog).getByRole('button', { name: '确认归档' }))

    await waitFor(() => expect(api.confirmArchive).toHaveBeenCalledWith(448))
    await waitFor(() => expect(onArchived).toHaveBeenCalledTimes(1))
  })
})

describe('逐项动作：行内的生成类按钮各自打到对应接口', () => {
  it('监督卡检测 / 单项重新生成 / 工作日记正文 三条链路不串', async () => {
    api.getArchiveChecklist.mockResolvedValue({
      ...checklist(),
      items: [
        item({ code: 'lt_1', name: '案卷封面', required: true, completed: true, source: 'template', template: 'case_cover' }),
        item({
          code: 'lt_2',
          name: '律师办案工作日记',
          required: false,
          completed: true,
          source: 'template',
          template: 'lawyer_work_log',
        }),
        item({ code: 'lt_19', name: '办案质量监督卡', required: true, completed: false, source: 'manual', auto_detect: 'supervision_card' }),
      ],
    })
    api.detectSupervisionCard.mockResolvedValue({ success: true, found: true, page_number: 19, material_id: 31, error: null })
    api.generateArchiveItemDoc.mockResolvedValue({
      success: true,
      template_subtype: 'case_cover',
      filename: '1-封面.pdf',
      material_id: 32,
      error: null,
    })
    api.generateWorkLogContent.mockResolvedValue({ success: true, content_preview: '', is_real: true })

    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    const card = screen.getByText('办案质量监督卡').closest('li') as HTMLElement
    fireEvent.click(within(card).getByRole('button', { name: /检测办案质量监督卡/ }))
    await waitFor(() => expect(api.detectSupervisionCard).toHaveBeenCalledWith(448))

    const cover = screen.getByText('案卷封面').closest('li') as HTMLElement
    fireEvent.click(within(cover).getByRole('button', { name: /单独重新生成这一份归档文书/ }))
    await waitFor(() => expect(api.generateArchiveItemDoc).toHaveBeenCalledWith(448, 'lt_1'))

    const workLog = screen.getByText('律师办案工作日记').closest('li') as HTMLElement
    fireEvent.click(within(workLog).getByRole('button', { name: /生成律师办案工作日记正文/ }))
    await waitFor(() => expect(api.generateWorkLogContent).toHaveBeenCalledWith(448))
  })
})

describe('产物条上的三颗按钮各有去处', () => {
  it('转原件为 A4 / 查看完整卷宗 / 下载完整卷宗 各打各的端点', async () => {
    api.getArchiveProducts.mockResolvedValue({ ...WITH_FINAL_PDF })
    api.getArchiveA4Report.mockResolvedValue({
      checked: 1,
      unreadable: 0,
      total_pages: 2,
      non_a4_pages: 1,
      non_a4: [{ material_id: 11, filename: '甲.pdf', kind: 'pdf', pages: 2, non_a4_pages: 1, sizes: ['612×792'] }],
    })
    const open = vi.spyOn(window, 'open').mockImplementation(() => null)

    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    fireEvent.click(await screen.findByRole('button', { name: '转原件为 A4' }))
    await waitFor(() => expect(api.scaleArchiveToA4).toHaveBeenCalledWith(448))

    fireEvent.click(screen.getByRole('button', { name: '查看完整卷宗' }))
    await waitFor(() => expect(open).toHaveBeenCalled())
    expect(String(open.mock.calls[0]?.[0])).toContain('/api/v1/contracts/448/archive/final-pdf?preview=1')

    fireEvent.click(screen.getByRole('button', { name: '下载完整卷宗' }))
    await waitFor(() => expect(open).toHaveBeenCalledTimes(2))
    // 下载是 attachment，预览才带 ?preview=1
    expect(String(open.mock.calls[1]?.[0])).toContain('/api/v1/contracts/448/archive/final-pdf')
    expect(String(open.mock.calls[1]?.[0])).not.toContain('preview=1')
    open.mockRestore()
  })

  it('映射预览弹窗里的「开始同步」→ 真的开始写（并把弹窗关掉）', async () => {
    api.getCaseMaterialMatchMap.mockResolvedValue({
      summary: [{ archive_item_code: 'lt_4', archive_item_name: '委托合同、风险告知书', total_count: 2, case_count: 2, already_synced: false }],
      unmatched_case_materials: [{ id: 5, type_name: '律师函' }],
    })

    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    fireEvent.pointerDown(screen.getByRole('button', { name: '更多归档动作' }))
    fireEvent.click(await screen.findByRole('menuitem', { name: /先看映射/ }))

    // 映射还没拉回来时「开始同步」是禁用的（不能盲同步）：等它变成可点再点
    const syncBtn = (await screen.findByRole('button', { name: '开始同步' })) as HTMLButtonElement
    await waitFor(() => expect(syncBtn.disabled).toBe(false))
    fireEvent.click(syncBtn)

    await waitFor(() => expect(api.syncCaseMaterials).toHaveBeenCalledWith(448))
    await waitFor(() => expect(screen.queryByText('案件材料会同步到哪里')).toBeNull())
  })
})

describe('清单项与材料的预览都先换票再开（磁盘路径不是 URL）', () => {
  function stubOpen() {
    return vi.spyOn(window, 'open').mockImplementation(() => null)
  }

  it('点材料名 → 走 material preview 端点', async () => {
    const open = stubOpen()
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    fireEvent.click(screen.getByRole('button', { name: '预览 甲.pdf' }))
    await waitFor(() => expect(open).toHaveBeenCalled())
    expect(String(open.mock.calls[0]?.[0])).toContain('/api/v1/contracts/448/archive/materials/11/preview')
    open.mockRestore()
  })

  it('点已完成的清单项名称 → 走 download-item 的预览形态（合并成一份 PDF）', async () => {
    const open = stubOpen()
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    fireEvent.click(screen.getByRole('button', { name: /委托合同、风险告知书/ }))
    await waitFor(() => expect(open).toHaveBeenCalled())
    expect(String(open.mock.calls[0]?.[0])).toContain('/api/v1/contracts/448/archive/download-item/lt_4?preview=1')
    open.mockRestore()
  })
})

describe('触屏跨项移动（移动到…菜单）', () => {
  it('菜单列出其他清单项（不含当前项），选一项调 moveArchiveMaterial', async () => {
    wrap(<ArchiveChecklistPanel contractId={448} onArchived={vi.fn()} wide />)
    await screen.findByText('诉讼/仲裁')

    const trigger = screen.getByRole('button', { name: '移动到其他清单项 甲.pdf' })
    fireEvent.pointerDown(trigger, { button: 0, ctrlKey: false })
    const item = await screen.findByRole('menuitem', { name: '移动到「办案质量监督卡」' })
    fireEvent.click(item)
    await waitFor(() => expect(api.moveArchiveMaterial).toHaveBeenCalledWith(448, 11, 'lt_19'))
  })
})
