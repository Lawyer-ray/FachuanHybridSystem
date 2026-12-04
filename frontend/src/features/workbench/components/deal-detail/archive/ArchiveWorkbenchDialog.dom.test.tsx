// @vitest-environment jsdom
/**
 * 归档**工作台**（`ArchiveWorkbenchDialog`）的骨架约定。
 *
 * 1. **工作台本身就是一层 Dialog，预览不许再叠一层**。在 Dialog 上再开 Dialog 是
 *    modal-on-modal：两层遮罩、Esc 先关内层、焦点陷阱互相抢（见文件头那段取舍）。
 *    所以替换词预览 / 文件夹同步都是**右栏主从切换**，全屏永远只有 `role=dialog` 一个。
 * 2. **右栏只在预览时占位**。原来那条常驻 380px 侧栏不预览时整条是空的
 *    （2026-12-03 用户实指「留空一点用都没有」），收起是**收窄**不是卸载动画——
 *    内容要等 300ms 过渡结束才卸载，否则会出现「内容瞬间消失、框还在慢慢收」的抖动。
 * 3. **关掉工作台要把右栏清干净**：下次打开不该还挂着上一份预览。
 * 4. **演示回放的识别结果长在清单上**：工作台只负责把「归位结果」从回放面板提上来
 *    交给清单（两边是兄弟节点），关掉演示开关就清空——它是演出，不写库、不残留。
 */
import { useState } from 'react'

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  getArchiveChecklist: vi.fn(),
  getArchiveProducts: vi.fn(),
  getArchiveA4Report: vi.fn(),
  generateArchiveFolder: vi.fn(),
  syncCaseMaterials: vi.fn(),
  toggleCompactArchive: vi.fn(),
  uploadArchiveItem: vi.fn(),
  deleteArchiveMaterial: vi.fn(),
  clearAllArchiveMaterials: vi.fn(),
  reorderArchiveMaterials: vi.fn(),
  moveArchiveMaterial: vi.fn(),
  scaleArchiveToA4: vi.fn(),
  confirmArchive: vi.fn(),
  getCaseMaterialMatchMap: vi.fn(),
  getLatestFolderScan: vi.fn(),
  listFolderScanSubfolders: vi.fn(),
  startFolderScan: vi.fn(),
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

import { ArchiveWorkbenchDialog } from './ArchiveWorkbenchDialog'

/**
 * 19 项的现实形态：扫描脚本按**展示序号**（1 基）归位（第 4、5、6、8、9、11、17、18、19 项），
 * 所以清单必须真的有那么多项，否则演出结果无处可落。
 */
function checklist19() {
  return {
    archive_category: 'litigation',
    archive_category_label: '诉讼/仲裁',
    compact_archive: false,
    items: Array.from({ length: 19 }, (_, i) => ({
      code: `lt_${i + 1}`,
      name: `第 ${i + 1} 项`,
      template: null,
      auto_detect: null,
      required: i < 3,
      source: 'manual',
      completed: false,
      material_ids: [],
      materials: [],
      has_case_material: false,
    })),
    completed_count: 0,
    total_count: 19,
    required_completed_count: 0,
    required_total_count: 3,
    completion_percentage: 0,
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

function wrap(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}

function dialog(props: Partial<React.ComponentProps<typeof ArchiveWorkbenchDialog>> = {}) {
  return (
    <ArchiveWorkbenchDialog
      open
      onOpenChange={vi.fn()}
      contractId={448}
      contractName="某项目"
      onArchived={vi.fn()}
      {...props}
    />
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  api.getArchiveChecklist.mockResolvedValue(checklist19())
  api.getArchiveProducts.mockResolvedValue({ ...EMPTY_PRODUCTS })
  api.getArchiveA4Report.mockResolvedValue({ checked: 0, unreadable: 0, total_pages: 0, non_a4_pages: 0, non_a4: [] })
  api.getArchiveTemplatePreview.mockResolvedValue({ success: true, data: [{ key: '案由', value: '合同纠纷', status: 'ok' }], has_overrides: false })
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

describe('骨架：一层弹窗、两栏主从', () => {
  it('open=false 时不渲染任何东西（挂在工作台入口上不该常驻一层遮罩）', () => {
    wrap(dialog({ open: false }))
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('有合同名就用合同名，没有就退回「合同 #id」（描述行不能是空的）', async () => {
    const { unmount } = wrap(dialog())
    const d = await screen.findByRole('dialog')
    expect(within(d).getByText(/某项目 · 逐项核对材料，达标后确认归档/)).toBeTruthy()
    unmount()

    wrap(dialog({ contractName: undefined }))
    const d2 = await screen.findByRole('dialog')
    expect(within(d2).getByText(/合同 #448 · 逐项核对材料，达标后确认归档/)).toBeTruthy()
  })

  it('点模板项的「预览替换词」→ 右栏换成该面板，全屏仍然只有一层 dialog', async () => {
    api.getArchiveChecklist.mockResolvedValue({
      ...checklist19(),
      items: [
        {
          code: 'lt_1',
          name: '案卷封面',
          template: 'case_cover',
          auto_detect: null,
          required: true,
          source: 'template',
          completed: true,
          material_ids: [],
          materials: [],
          has_case_material: false,
        },
        ...checklist19().items.slice(1),
      ],
    })
    wrap(dialog())
    await screen.findByText('诉讼/仲裁')

    expect(screen.getAllByRole('dialog')).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: /预览替换词/ }))

    expect(await screen.findByText(/替换词预览：模板里每个占位符/)).toBeTruthy()
    expect(screen.getAllByRole('dialog')).toHaveLength(1)
    expect(api.getArchiveTemplatePreview).toHaveBeenCalledWith(448, 'case_cover')

    // 内嵌面板自己的「关闭」也只是收回右栏，不关工作台
    fireEvent.click(screen.getByRole('button', { name: '关闭' }))
    await waitFor(() => expect(screen.queryByRole('button', { name: /收起预览/ })).toBeNull())
    expect(screen.getByText('诉讼/仲裁')).toBeTruthy()
  })

  it('「收起预览」是收窄不是瞬间消失：过渡结束后内容才卸载', async () => {
    api.getArchiveChecklist.mockResolvedValue({
      ...checklist19(),
      items: [
        {
          code: 'lt_1',
          name: '案卷封面',
          template: 'case_cover',
          auto_detect: null,
          required: true,
          source: 'template',
          completed: true,
          material_ids: [],
          materials: [],
          has_case_material: false,
        },
        ...checklist19().items.slice(1),
      ],
    })
    wrap(dialog())
    await screen.findByText('诉讼/仲裁')

    fireEvent.click(screen.getByRole('button', { name: /预览替换词/ }))
    await screen.findByText(/替换词预览：模板里每个占位符/)

    // 收起动画是 300ms：这里接管定时器，把「先保留内容、动画结束才卸载」两步分开验
    vi.useFakeTimers()
    try {
      fireEvent.click(screen.getByRole('button', { name: /收起预览/ }))
      // 立刻卸载会「内容先没、框还在慢慢收」
      expect(screen.queryByText(/替换词预览：模板里每个占位符/)).toBeTruthy()
      act(() => {
        vi.advanceTimersByTime(300)
      })
      expect(screen.queryByText(/替换词预览：模板里每个占位符/)).toBeNull()
    } finally {
      vi.useRealTimers()
    }
  })

  it('点「从合同文件夹同步」→ 右栏换成同步面板（同样不叠第二层弹窗）', async () => {
    wrap(dialog())
    await screen.findByText('诉讼/仲裁')

    fireEvent.click(screen.getByRole('button', { name: '从合同文件夹同步' }))

    // 内置同步面板的返回按钮是它自己的（工作台的「收起预览」还在上面）
    const back = await screen.findByRole('button', { name: '返回' })
    expect(screen.getAllByRole('dialog')).toHaveLength(1)
    await waitFor(() => expect(api.getLatestFolderScan).toHaveBeenCalledWith(448))

    // 「返回」把右栏交还给清单（不是关掉整个工作台）
    fireEvent.click(back)
    await waitFor(() => expect(screen.queryByRole('button', { name: '返回' })).toBeNull())
    expect(screen.queryByRole('button', { name: /收起预览/ })).toBeNull()
    expect(screen.getByText('诉讼/仲裁')).toBeTruthy()
  })
})

describe('关掉工作台要把右栏清干净', () => {
  it('关掉再打开：右栏是收起的，不会还挂着上一份预览', async () => {
    function Harness() {
      const [open, setOpen] = useState(true)
      return (
        <>
          <button type="button" onClick={() => setOpen(true)}>
            重新打开工作台
          </button>
          <ArchiveWorkbenchDialog
            open={open}
            onOpenChange={setOpen}
            contractId={448}
            contractName="某项目"
            onArchived={vi.fn()}
          />
        </>
      )
    }
    api.getArchiveChecklist.mockResolvedValue({
      ...checklist19(),
      items: [
        {
          code: 'lt_1',
          name: '案卷封面',
          template: 'case_cover',
          auto_detect: null,
          required: true,
          source: 'template',
          completed: true,
          material_ids: [],
          materials: [],
          has_case_material: false,
        },
        ...checklist19().items.slice(1),
      ],
    })
    wrap(<Harness />)
    await screen.findByText('诉讼/仲裁')

    fireEvent.click(screen.getByRole('button', { name: /预览替换词/ }))
    await screen.findByText(/替换词预览：模板里每个占位符/)

    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())

    fireEvent.click(screen.getByRole('button', { name: '重新打开工作台' }))
    await screen.findByText('诉讼/仲裁')
    // pane 已被 onOpenChange 清掉 → 右栏收起：对辅助技术不可见（aria-hidden）、也不可聚焦
    expect(screen.queryByRole('button', { name: /收起预览/ })).toBeNull()
    const railBack = screen.getByRole('button', { name: /收起预览/, hidden: true })
    expect(railBack.getAttribute('tabindex')).toBe('-1')
  })
})

describe('演示回放：识别结果长在清单上（工作台只把两边接起来）', () => {
  it('scanReplay=false（正常办案路径）→ 没有扫描条，也没有「扫描归位」材料', async () => {
    wrap(dialog())
    await screen.findByText('诉讼/仲裁')
    expect(screen.queryByText(/扫描仪 · 12 页/)).toBeNull()
    expect(screen.queryByText('扫描归位')).toBeNull()
  })

  it('回放推到终态 → 清单里出现归位的扫描件、完成度跟着涨，且一份都没写库', async () => {
    wrap(dialog({ scanReplay: true }))
    await screen.findByText('诉讼/仲裁')
    expect(screen.getByText('扫描仪 · 12 页 / 已识别 0/12')).toBeTruthy()
    expect(screen.queryByText('扫描归位')).toBeNull()

    // 「跳过」直接把播放位置推到终态（逐页推进是装饰，这里不需要假定时器）
    fireEvent.click(screen.getByRole('button', { name: '跳过' }))

    expect(screen.getByText('扫描仪 · 12 页 / 已识别 12/12')).toBeTruthy()
    // 只补空项：3 页新文书 → 3 行「扫描归位」，不会和已有正本重复成两行
    expect(await screen.findByText('会见当事人谈话笔录（扫描件）.pdf')).toBeTruthy()
    expect(screen.getByText('承办律师代理意见（扫描件）.pdf')).toBeTruthy()
    expect(screen.getByText('集体讨论记录（扫描件）.pdf')).toBeTruthy()
    expect(screen.getAllByText('扫描归位')).toHaveLength(3)
    // 完成度按演出补进来（0/19 → 3/19），但**不写库**
    expect(screen.getByText('3/19')).toBeTruthy()
    expect(api.uploadArchiveItem).not.toHaveBeenCalled()
    expect(api.generateArchiveFolder).not.toHaveBeenCalled()
  })

  it('关掉演示开关就清空上一场的归位结果（下次打开不该还挂着那份材料）', async () => {
    const { rerender } = wrap(dialog({ scanReplay: true }))
    await screen.findByText('诉讼/仲裁')
    fireEvent.click(screen.getByRole('button', { name: '跳过' }))
    expect(await screen.findByText('会见当事人谈话笔录（扫描件）.pdf')).toBeTruthy()

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    rerender(
      <QueryClientProvider client={qc}>
        <ArchiveWorkbenchDialog
          open
          onOpenChange={vi.fn()}
          contractId={448}
          contractName="某项目"
          onArchived={vi.fn()}
          scanReplay={false}
        />
      </QueryClientProvider>,
    )

    await waitFor(() => expect(screen.queryByText('会见当事人谈话笔录（扫描件）.pdf')).toBeNull())
    expect(screen.getByText('0/19')).toBeTruthy()
  })
})
