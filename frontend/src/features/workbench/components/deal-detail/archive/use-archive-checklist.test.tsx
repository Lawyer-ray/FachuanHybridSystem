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
  toast: { success: vi.fn(), error: vi.fn() },
}))

vi.mock('../../../api', () => ({
  getArchiveChecklist: h.getArchiveChecklist,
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

beforeEach(() => {
  vi.clearAllMocks()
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

    h.openArchiveInOA.mockResolvedValue({ message: '已在服务端打开' })
    await act(() => result.current.openOA())
    expect(h.toast.success).toHaveBeenCalledWith('已在服务端打开', { duration: 6000 })

    h.openArchiveInOA.mockResolvedValue({})
    await act(() => result.current.openOA())
    expect(h.toast.success).toHaveBeenCalledWith('已在服务端浏览器打开 OA 归档页', { duration: 6000 })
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
