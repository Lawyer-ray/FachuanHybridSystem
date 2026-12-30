// @vitest-environment jsdom
/**
 * 归档检查清单的数据层。
 *
 * 钉三件事，都是「不报错但说错话」的类型：
 * ① **部分失败不能吞**：后端 `success=true` 也可能是「生成 5 份、2 份报错」，
 *    一律报「已生成 5 份」等于把失败藏起来；
 * ② **排序失败要能回滚**：`reorder` 返回布尔给调用方回滚乐观更新，丢了它界面就永久错序；
 * ③ **一个 `busy` 槽位只允许一件在跑**：同一时刻两个长动作（生成文件夹 + 同步材料）
 *    会让后端两个事务互相覆盖清单。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  getArchiveChecklist: vi.fn(),
  getArchiveProducts: vi.fn(),
  generateArchiveFolder: vi.fn(),
  syncCaseMaterials: vi.fn(),
  scaleArchiveToA4: vi.fn(),
  toggleCompactArchive: vi.fn(),
  uploadArchiveItem: vi.fn(),
  deleteArchiveMaterial: vi.fn(),
  reorderArchiveMaterials: vi.fn(),
  moveArchiveMaterial: vi.fn(),
  clearAllArchiveMaterials: vi.fn(),
  learnArchiveRules: vi.fn(),
  openArchiveInOA: vi.fn(),
  startArchiveTakeover: vi.fn(),
  startStampTakeover: vi.fn(),
  toast: { success: vi.fn(), error: vi.fn() },
}))

vi.mock('../../../api', () => ({
  getArchiveChecklist: h.getArchiveChecklist,
  getArchiveProducts: h.getArchiveProducts,
  generateArchiveFolder: h.generateArchiveFolder,
  syncCaseMaterials: h.syncCaseMaterials,
  scaleArchiveToA4: h.scaleArchiveToA4,
  toggleCompactArchive: h.toggleCompactArchive,
  uploadArchiveItem: h.uploadArchiveItem,
  deleteArchiveMaterial: h.deleteArchiveMaterial,
  reorderArchiveMaterials: h.reorderArchiveMaterials,
  moveArchiveMaterial: h.moveArchiveMaterial,
  clearAllArchiveMaterials: h.clearAllArchiveMaterials,
  learnArchiveRules: h.learnArchiveRules,
  openArchiveInOA: h.openArchiveInOA,
  startArchiveTakeover: h.startArchiveTakeover,
}))
vi.mock('sonner', () => ({ toast: h.toast }))
vi.mock('@/lib/errors', () => ({
  errMessage: (e: unknown, fallback: string) => (e instanceof Error ? e.message : fallback),
}))

import { archiveChecklistKey, useArchiveActions, useArchiveChecklist } from './use-archive-checklist'

const CONTRACT = 448

function wrapper({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>
}

const renderActions = () => renderHook(() => useArchiveActions(CONTRACT), { wrapper })

/** 「盘上还没有任何归档产物」：所有用例的默认底座，专测产物的用例再改 */
const NO_PRODUCTS = {
  has_folder: false,
  archive_dir: '',
  is_cloud: false,
  files: [],
  final_pdf_name: null,
  final_pdf_page_count: null,
  final_pdf_size_bytes: null,
  final_pdf_modified_at: null,
}

/** 盘上已经有一份 19 页的整卷（＝演示库 project 8 的真实形态） */
const WITH_FINAL_PDF = {
  has_folder: true,
  archive_dir: '/media/demo/归档文件夹',
  is_cloud: false,
  files: [
    { name: '1-案卷封面（甲）_20261203.docx', size_bytes: 14414, is_final_pdf: false, modified_at: null },
    { name: '5-Final案卷材料（甲）_20261203.pdf', size_bytes: 1035844, is_final_pdf: true, modified_at: '2026-12-03T12:50:00+08:00' },
  ],
  final_pdf_name: '5-Final案卷材料（甲）_20261203.pdf',
  final_pdf_page_count: 19,
  final_pdf_size_bytes: 1035844,
  final_pdf_modified_at: '2026-12-03T12:50:00+08:00',
}

beforeEach(() => {
  vi.clearAllMocks()
  h.getArchiveProducts.mockResolvedValue({ ...NO_PRODUCTS })
})
afterEach(() => vi.restoreAllMocks())

describe('useArchiveChecklist：只读查询', () => {
  it('enabled=false 时不发请求', () => {
    h.getArchiveChecklist.mockResolvedValue({ items: [] })
    renderHook(() => useArchiveChecklist(CONTRACT, false), { wrapper })
    expect(h.getArchiveChecklist).not.toHaveBeenCalled()
  })

  it('enabled=true 时按合同 id 取清单，query key 与确认弹窗一致', async () => {
    h.getArchiveChecklist.mockResolvedValue({ items: [], compact_archive: false })
    const { result } = renderHook(() => useArchiveChecklist(CONTRACT, true), { wrapper })
    await waitFor(() => expect(result.current.isSuccess).toBe(true))
    expect(h.getArchiveChecklist).toHaveBeenCalledWith(CONTRACT)
    expect(archiveChecklistKey(CONTRACT)).toEqual(['workbench', 'archive-checklist', CONTRACT])
  })
})

describe('归档产物：读盘上已经生成的东西（不必先点「生成」）', () => {
  it('工作台一打开就能拿到完整卷宗：文件名 / 页数 / 绝对路径 / 生成时间', async () => {
    h.getArchiveProducts.mockResolvedValue({ ...WITH_FINAL_PDF })
    const { result } = renderActions()

    await waitFor(() => expect(result.current.artifacts).not.toBeNull())
    const artifacts = result.current.artifacts
    expect(h.getArchiveProducts).toHaveBeenCalledWith(CONTRACT)
    expect(artifacts?.finalPdfName).toBe('5-Final案卷材料（甲）_20261203.pdf')
    expect(artifacts?.finalPdfPageCount).toBe(19)
    // 路径要拼成 OA 提交用的绝对路径（后端按它反查文件夹绑定）
    expect(artifacts?.finalPdfPath).toBe('/media/demo/归档文件夹/5-Final案卷材料（甲）_20261203.pdf')
    expect(artifacts?.docCount).toBe(2)
    expect(artifacts?.generatedAt).toBe('2026-12-03T12:50:00+08:00')
    // 读盘读不出「谁没并进卷宗」，警告必须为空（不能凭空造一条残卷警告）
    expect(artifacts?.warnings).toEqual([])
  })

  it('本次生成带回来的 warnings 要盖在盘上产物上（残卷警告不能只活在 toast 里）', async () => {
    h.getArchiveProducts.mockResolvedValue({ ...WITH_FINAL_PDF })
    h.generateArchiveFolder.mockResolvedValue({
      success: true,
      generated_docs: ['5-Final案卷材料（甲）_20261203.pdf'],
      archive_dir: '/media/demo/归档文件夹',
      warnings: ['4-案卷材料：乙.pdf 材料文件缺失/无法合并，未并入本卷（请补传后再生成）'],
    })
    const { result } = renderActions()

    await act(() => result.current.generateFolder())
    await waitFor(() => expect(result.current.artifacts?.warnings).toHaveLength(1))
    expect(result.current.artifacts?.warnings[0]).toContain('乙.pdf')
    // 其余字段仍以盘上为准（生成后 invalidate 重取，不会因为回包缺字段就清空）
    expect(result.current.artifacts?.finalPdfPageCount).toBe(19)
  })

  it('盘上还没有产物时 artifacts 为空：界面要说「还没生成」而不是挂着旧状态', async () => {
    const { result } = renderActions()
    await waitFor(() => expect(h.getArchiveProducts).toHaveBeenCalled())
    await waitFor(() => expect(result.current.artifacts).not.toBeNull())
    expect(result.current.artifacts?.finalPdfName).toBeNull()
  })
})

describe('生成归档文件夹：部分失败必须说出来', () => {
  it('全成功报生成份数', async () => {
    h.generateArchiveFolder.mockResolvedValue({ success: true, generated_docs: ['a.docx', 'b.pdf'] })
    const { result } = renderActions()
    await act(() => result.current.generateFolder())
    expect(h.toast.success).toHaveBeenCalledWith('已生成 2 份归档文书', { duration: 6000 })
  })

  it('success=true 但有 errors 时，文案要点出失败份数与首条原因', async () => {
    h.generateArchiveFolder.mockResolvedValue({
      success: true,
      generated_docs: ['a.docx'],
      errors: ['模板缺失：起诉状', '文件夹未绑定'],
    })
    const { result } = renderActions()
    await act(() => result.current.generateFolder())
    expect(h.toast.success).toHaveBeenCalledWith(
      '已生成 1 份，另有 2 份失败：模板缺失：起诉状',
      { duration: 6000 },
    )
  })

  it('success=false 抛错并走失败文案；errors 为空时用兜底话术', async () => {
    h.generateArchiveFolder.mockResolvedValue({ success: false, errors: ['文件夹未绑定'] })
    const { result } = renderActions()
    await act(() => result.current.generateFolder())
    expect(h.toast.error).toHaveBeenCalledWith('文件夹未绑定', { duration: 8000 })

    h.generateArchiveFolder.mockResolvedValue({ success: false })
    await act(() => result.current.generateFolder())
    expect(h.toast.error).toHaveBeenCalledWith('生成失败', { duration: 8000 })
  })
})

describe('生成归档文件夹：自动转 A4', () => {
  it('非 A4 页被自动规范化时，成功提示里带上页数', async () => {
    h.generateArchiveFolder.mockResolvedValue({
      success: true,
      generated_docs: ['1.docx', '2.docx', '3.docx', '4.pdf', '5.pdf'],
      a4_normalized_pages: 2,
    })
    const { result } = renderActions()
    await act(() => result.current.generateFolder())
    expect(h.toast.success).toHaveBeenCalledWith('已生成 5 份归档文书，A4 规范化 2 页', { duration: 6000 })
  })

  it('全卷本来就是 A4（0 页）时不多说一句', async () => {
    h.generateArchiveFolder.mockResolvedValue({
      success: true,
      generated_docs: ['1.docx', '2.docx'],
      a4_normalized_pages: 0,
    })
    const { result } = renderActions()
    await act(() => result.current.generateFolder())
    expect(h.toast.success).toHaveBeenCalledWith('已生成 2 份归档文书', { duration: 6000 })
  })
})

describe('其余动作：后端文案优先，缺了才用本地兜底', () => {
  it('同步材料', async () => {
    h.syncCaseMaterials.mockResolvedValue({ message: '已同步 3 个文件', synced_count: 3 })
    const { result } = renderActions()
    await act(() => result.current.syncCaseMaterials())
    expect(h.toast.success).toHaveBeenCalledWith('已同步 3 个文件', { duration: 6000 })

    h.syncCaseMaterials.mockResolvedValue({ synced_count: 4 })
    await act(() => result.current.syncCaseMaterials())
    expect(h.toast.success).toHaveBeenCalledWith('同步完成，4 个文件', { duration: 6000 })
  })

  it('A4 缩放', async () => {
    h.scaleArchiveToA4.mockResolvedValue({ message: '已缩放', scaled_count: 9 })
    const { result } = renderActions()
    await act(() => result.current.scaleToA4())
    expect(h.toast.success).toHaveBeenCalledWith('已缩放', { duration: 6000 })

    h.scaleArchiveToA4.mockResolvedValue({ scaled_count: 9 })
    await act(() => result.current.scaleToA4())
    expect(h.toast.success).toHaveBeenCalledWith('已缩放 9 页', { duration: 6000 })
  })

  it('精简视图开关：两向文案不同', async () => {
    const { result } = renderActions()
    h.toggleCompactArchive.mockResolvedValue({ compact_archive: true })
    await act(() => result.current.toggleCompact())
    expect(h.toast.success).toHaveBeenCalledWith('已切换为精简视图（只显示已完成与模板项）', { duration: 6000 })

    h.toggleCompactArchive.mockResolvedValue({ compact_archive: false })
    await act(() => result.current.toggleCompact())
    expect(h.toast.success).toHaveBeenCalledWith('已显示全部清单项', { duration: 6000 })
  })

  it('一次选多个文件时按顺序逐个上传（后端一次只收一个）', async () => {
    h.uploadArchiveItem.mockResolvedValue({})
    const { result } = renderActions()
    const files = [new File(['1'], 'a.pdf'), new File(['2'], 'b.pdf')]
    await act(() => result.current.upload('judgment', files))

    expect(h.uploadArchiveItem).toHaveBeenCalledTimes(2)
    expect(h.uploadArchiveItem).toHaveBeenNthCalledWith(1, CONTRACT, 'judgment', files[0])
    expect(h.uploadArchiveItem).toHaveBeenNthCalledWith(2, CONTRACT, 'judgment', files[1])
    expect(h.toast.success).toHaveBeenCalledWith('已上传 2 个文件', { duration: 6000 })
  })

  it('删除 / 移动 / 清空 / 学规则 / 开 OA', async () => {
    const { result } = renderActions()

    h.deleteArchiveMaterial.mockResolvedValue(undefined)
    await act(() => result.current.remove(91))
    expect(h.deleteArchiveMaterial).toHaveBeenCalledWith(CONTRACT, 91)
    expect(h.toast.success).toHaveBeenCalledWith('已删除材料', { duration: 6000 })

    h.moveArchiveMaterial.mockResolvedValue(undefined)
    await act(() => result.current.move(91, 'evidence'))
    expect(h.moveArchiveMaterial).toHaveBeenCalledWith(CONTRACT, 91, 'evidence')
    expect(h.toast.success).toHaveBeenCalledWith('已移动材料', { duration: 6000 })

    h.clearAllArchiveMaterials.mockResolvedValue({ deleted_count: 7 })
    await act(() => result.current.clearAll())
    expect(h.toast.success).toHaveBeenCalledWith('已清空 7 份归档材料', { duration: 6000 })

    h.learnArchiveRules.mockResolvedValue({ message: '学习了 4 条', learned: 4, updated: 1, skipped: 2 })
    await act(() => result.current.learnRules())
    expect(h.toast.success).toHaveBeenCalledWith('学习了 4 条', { duration: 6000 })

    h.learnArchiveRules.mockResolvedValue({ learned: 4, updated: 1, skipped: 2 })
    await act(() => result.current.learnRules())
    expect(h.toast.success).toHaveBeenCalledWith('学习完成：新增 4 条、更新 1 条、跳过 2 条', { duration: 6000 })

    h.startArchiveTakeover.mockResolvedValue({ session_id: 's-open', status: 'running', url: 'https://ims.jtn.com/projclose/x' })
    await act(() => result.current.openOA())
    expect(h.startArchiveTakeover).toHaveBeenCalledWith(CONTRACT)
    expect(result.current.archiveTakeover).toEqual({
      sessionId: 's-open',
      url: 'https://ims.jtn.com/projclose/x',
    })
    // 接管模式不弹成功 toast：拿到 session 直接由面板渲染 BrowserTakeoverDialog
    expect(h.toast.success).not.toHaveBeenCalledWith('已在服务端打开', { duration: 6000 })
    act(() => result.current.dismissArchiveTakeover())
    expect(result.current.archiveTakeover).toBeNull()
  })

  it('失败时用 errMessage(具体错误, 兜底文案)', async () => {
    h.syncCaseMaterials.mockRejectedValue(new Error('网络中断'))
    const { result } = renderActions()
    await act(() => result.current.syncCaseMaterials())
    expect(h.toast.error).toHaveBeenCalledWith('网络中断', { duration: 8000 })

    h.syncCaseMaterials.mockRejectedValue('非 Error 的抛错')
    await act(() => result.current.syncCaseMaterials())
    expect(h.toast.error).toHaveBeenCalledWith('同步案件材料失败', { duration: 8000 })
  })
})

describe('reorder：返回布尔给调用方回滚', () => {
  it('成功返回 true', async () => {
    h.reorderArchiveMaterials.mockResolvedValue(undefined)
    const { result } = renderActions()
    await expect(result.current.reorder('judgment', [92, 91])).resolves.toBe(true)
    expect(h.reorderArchiveMaterials).toHaveBeenCalledWith(CONTRACT, { judgment: [92, 91] })
  })

  it('失败返回 false（不能抛，否则调用方的乐观更新回滚不了）', async () => {
    h.reorderArchiveMaterials.mockRejectedValue(new Error('顺序冲突'))
    const { result } = renderActions()
    await expect(result.current.reorder('judgment', [92, 91])).resolves.toBe(false)
    // 注意：reorder 的 catch 只传文案、没传 duration（与 run() 不一致，但当前实现就是这样，
    // 这条断言钉的是「错要报出来」，不是那条口径差异）
    expect(h.toast.error).toHaveBeenCalledWith('顺序冲突')
  })
})

describe('busy 槽位：同一时刻只允许一件在跑', () => {
  it('第一个动作未完成时，第二个动作被忽略', async () => {
    let release!: (v: unknown) => void
    h.syncCaseMaterials.mockReturnValue(new Promise((r) => (release = r)))
    h.scaleArchiveToA4.mockResolvedValue({ scaled_count: 3 })

    const { result } = renderActions()
    let first!: Promise<void>
    act(() => {
      first = result.current.syncCaseMaterials()
    })
    await waitFor(() => expect(result.current.busy).toBe('sync'))

    await act(() => result.current.scaleToA4())
    expect(h.scaleArchiveToA4).not.toHaveBeenCalled()

    await act(async () => {
      release({ synced_count: 1 })
      await first
    })
    expect(result.current.busy).toBeNull()
    expect(h.scaleArchiveToA4).not.toHaveBeenCalled()
  })
})
