// @vitest-environment jsdom
/**
 * useSpecialPhases：专项阶段的数据装配（jsdom + QueryClient）。
 *
 * 被测契约：
 * - 阶段来自 `GET contracts/{id}/stages`；为空时用**「办案」子树**里「序号-阶段名」兜底
 * - 阶段根只认「办案」（`looksLikeCaseFolder`）；认不出就不猜，留给律师在卡头指定
 * - 交付物来自合同文件夹：每级阶段一个 folder-entries 请求，目录名 = `<阶段根>/<编号>-<阶段名>`
 * - 实际文件顶掉同名计划项（避免「计划 3 份、实交 1 份」出现两行同名）
 * - 保存：先落本地再试后端；后端返回的树不带 `open` 时以本地展开态为准
 * - 展开/折叠只落本地，**不发 PUT**（曾经每点一下行就 PUT 一次）
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({
  getContractStages: vi.fn(),
  putContractStages: vi.fn(),
  listFolderEntries: vi.fn(),
  createFolderEntry: vi.fn(),
  renameFolderEntry: vi.fn(),
  deleteFolderEntry: vi.fn(),
  copyFolderEntry: vi.fn(),
}))

vi.mock('../../api', () => apiMock)
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }))

import { toast } from 'sonner'

import { useSpecialPhases } from './use-special-phases'

function folderEntries(folders: Array<{ name: string; file_count?: number }> = [], files: Array<{ name: string; subpath: string }> = []) {
  return {
    browsable: true,
    message: null,
    path_display: '/',
    subpath: '',
    parent_subpath: '',
    folders: folders.map((f) => ({ subpath: f.name, ...f })),
    files: files.map((f) => ({ size: 10, modified_at: '2026-10-20T10:00:00', ...f })),
  }
}

/** 合同根：两个收材料的夹 + 干活的「办案」夹（真实非诉项目的形状） */
const ROOTS = [{ name: '1-律师资料' }, { name: '2-客户资料' }, { name: '3-办案' }]

function wrapper() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>
}

function render(kind: 'case' | 'contract' = 'contract', ownerId: number | null = 9) {
  return renderHook(() => useSpecialPhases(kind, ownerId), { wrapper: wrapper() })
}

beforeEach(() => {
  vi.clearAllMocks()
  apiMock.getContractStages.mockResolvedValue([])
  apiMock.createFolderEntry.mockResolvedValue({})
  apiMock.renameFolderEntry.mockResolvedValue({})
  apiMock.deleteFolderEntry.mockResolvedValue({})
  apiMock.copyFolderEntry.mockResolvedValue({ subpath: 'x/copied', name: 'copied' })
  // 默认：根层三个夹，「办案」里还是空的（各用例自己往里放阶段目录）
  apiMock.listFolderEntries.mockImplementation((_kind: string, _id: number, subpath: string) =>
    Promise.resolve(subpath === '' ? folderEntries(ROOTS) : folderEntries()),
  )
})

describe('阶段来源', () => {
  it('ownerId 为 null 时不发任何请求（页面还没拿到 id）', async () => {
    const { result } = render('contract', null)
    await waitFor(() => expect(result.current.isLoading).toBe(false))
    expect(apiMock.getContractStages).not.toHaveBeenCalled()
    expect(apiMock.listFolderEntries).not.toHaveBeenCalled()
    expect(result.current.tree).toEqual([])
  })

  it('结构化阶段为空时，兜底只扫「办案」子树（律师资料 / 客户资料不上阶段表）', async () => {
    apiMock.listFolderEntries.mockImplementation((_kind: string, _id: number, subpath: string) => {
      if (subpath === '') return Promise.resolve(folderEntries(ROOTS))
      if (subpath === '3-办案') {
        return Promise.resolve(folderEntries([{ name: '1-尽职调查', file_count: 2 }, { name: '2-方案设计', file_count: 0 }]))
      }
      return Promise.resolve(folderEntries())
    })
    const { result } = render()
    // 阶段只可能来自办案夹：收材料的那两个夹不能升成阶段
    await waitFor(() => expect(result.current.stageRoot).toBe('3-办案'))
    await waitFor(() => expect(result.current.tree.map((n) => n.name)).toEqual(['尽职调查', '方案设计']))
    // 目录兜底只给**结构**（名称/目录序号），状态由 derivePhaseStates 从交付物重算：
    // 本用例两个阶段目录都没读到文件，所以依次是「进行中」「未开始」。
    expect(result.current.tree.map((n) => n.state)).toEqual(['doing', 'todo'])
    // 展开态：进行中的那一级默认展开（phaseFromFolder 的口径）
    expect(result.current.tree.map((n) => n.open)).toEqual([false, true])
  })

  it('根层没有「办案」目录时不猜：树为空，等律师在卡头指定', async () => {
    apiMock.listFolderEntries.mockImplementation((_kind: string, _id: number, subpath: string) =>
      Promise.resolve(subpath === '' ? folderEntries([{ name: '1-律师资料' }, { name: '2-客户资料' }]) : folderEntries()),
    )
    const { result } = render()
    await waitFor(() => expect(result.current.isLoading).toBe(false))
    expect(result.current.stageRoot).toBeNull()
    expect(result.current.tree).toEqual([])
    // 关键：没有拿 1-律师资料 当阶段去扫
    const paths = apiMock.listFolderEntries.mock.calls.map((c) => c[2])
    expect(paths).not.toContain('1-律师资料')
    expect(result.current.rootCandidates.map((c) => c.name)).toEqual(['1-律师资料', '2-客户资料'])
  })

  it('律师手动指定阶段根后，按指定目录读阶段并拼前缀', async () => {
    apiMock.listFolderEntries.mockImplementation((_kind: string, _id: number, subpath: string) => {
      if (subpath === '') return Promise.resolve(folderEntries([{ name: '1-律师资料' }, { name: '2-客户资料' }]))
      if (subpath === '2-客户资料') return Promise.resolve(folderEntries([{ name: '1-尽调', file_count: 1 }]))
      return Promise.resolve(folderEntries())
    })
    const { result } = render()
    await waitFor(() => expect(result.current.stageRoot).toBeNull())
    act(() => {
      result.current.setStageRoot('2-客户资料')
    })
    await waitFor(() => expect(result.current.tree.map((n) => n.name)).toEqual(['尽调']))
    expect(result.current.stageRoot).toBe('2-客户资料')
    expect(apiMock.listFolderEntries.mock.calls.map((c) => c[2])).toContain('2-客户资料')
  })

  it('结构化阶段非空时以它为准（不再用目录兜底）', async () => {
    apiMock.getContractStages.mockResolvedValue([
      { key: 'ph_1', name: '结构化阶段', acceptance: '', open: false, startDate: '', folders: [], deliverables: [] },
    ])
    const { result } = render()
    await waitFor(() => expect(result.current.tree.map((n) => n.name)).toEqual(['结构化阶段']))
  })

  it('读阶段失败时 stagesError 有文案，树为空（不白屏）', async () => {
    apiMock.getContractStages.mockRejectedValue(new Error('404'))
    const { result } = render()
    await waitFor(() => expect(result.current.stagesError).toBeTruthy())
    expect(result.current.tree).toEqual([])
  })
})

describe('交付物：按目录名读文件', () => {
  it('每级阶段一个 folder-entries 请求，目录名 = <阶段根>/<编号>-<阶段名>', async () => {
    apiMock.getContractStages.mockResolvedValue([
      { key: 'ph_1', name: '尽职调查', acceptance: '', open: true, startDate: '', folders: [], deliverables: [] },
      {
        key: 'ph_2',
        name: '方案设计',
        acceptance: '',
        open: false,
        startDate: '',
        folders: [{ key: 'ph_2_1', name: '职工安置', acceptance: '', open: false, startDate: '', folders: [], deliverables: [] }],
        deliverables: [],
      },
    ])
    render()
    await waitFor(() => {
      const paths = apiMock.listFolderEntries.mock.calls.map((c) => c[2])
      expect(paths).toContain('')
      // 阶段目录一律在「办案」下，不再和 1-律师资料 / 2-客户资料 平级
      expect(paths).toContain('3-办案')
      expect(paths).toContain('3-办案/1-尽职调查')
      expect(paths).toContain('3-办案/2-方案设计')
      expect(paths).toContain('3-办案/2.1-职工安置')
      expect(paths).not.toContain('1-尽职调查')
    })
  })

  it('老数据：阶段目录建在合同根下（办案里认不出这些阶段名）→ 仍按根层读，不把文件读空', async () => {
    apiMock.getContractStages.mockResolvedValue([
      { key: 'ph_1', name: '尽职调查', acceptance: '', open: true, startDate: '', folders: [], deliverables: [] },
    ])
    apiMock.listFolderEntries.mockImplementation((_kind: string, _id: number, subpath: string) => {
      if (subpath === '') {
        // 磁盘实况：两个收材料夹 + 办案（空）+ 老口径的 1-尽职调查（与它们平级）
        return Promise.resolve(folderEntries([...ROOTS, { name: '1-尽职调查', file_count: 1 }]))
      }
      if (subpath === '1-尽职调查') {
        return Promise.resolve(folderEntries([], [{ name: '《尽调报告》.pdf', subpath: '1-尽职调查/《尽调报告》.pdf' }]))
      }
      return Promise.resolve(folderEntries())
    })
    const { result } = render()
    await waitFor(() => expect(result.current.tree[0]?.deliverables).toHaveLength(1))
    const paths = apiMock.listFolderEntries.mock.calls.map((c) => c[2])
    expect(paths).toContain('1-尽职调查')
    expect(paths).not.toContain('3-办案/1-尽职调查')
  })

  it('阶段目录里的文件进交付物，且顶掉同名计划项', async () => {
    apiMock.getContractStages.mockResolvedValue([
      {
        key: 'ph_1',
        name: '尽职调查',
        acceptance: '',
        open: true,
        startDate: '',
        folders: [],
        deliverables: [
          { id: 'plan', date: '', name: '《尽调报告》', version: '', state: 'todo', planned: true },
          { id: 'keep', date: '', name: '《另案报告》', version: '', state: 'todo', planned: true },
        ],
      },
    ])
    apiMock.listFolderEntries.mockImplementation((_kind: string, _id: number, subpath: string) =>
      Promise.resolve(
        subpath === ''
          ? folderEntries(ROOTS)
          : subpath === '3-办案/1-尽职调查'
            ? folderEntries([], [{ name: '《尽调报告》.pdf', subpath: '3-办案/1-尽职调查/《尽调报告》.pdf' }])
            : folderEntries(),
      ),
    )
    const { result } = render()
    await waitFor(() => expect(result.current.tree[0]?.deliverables).toHaveLength(2))
    const names = result.current.tree[0]!.deliverables.map((d) => d.name)
    // 同名计划项被真实文件顶掉，未撞名的计划项保留（书名号在 splitVersion 里保留）
    expect(names).toContain('《另案报告》')
    const real = result.current.tree[0]!.deliverables.find((d) => d.id === 'file:3-办案/1-尽职调查/《尽调报告》.pdf')
    expect(real).toMatchObject({ planned: false, subpath: '3-办案/1-尽职调查/《尽调报告》.pdf' })
    expect(result.current.tree[0]!.deliverables.some((d) => d.id === 'plan')).toBe(false)
    expect(result.current.tree[0]!.deliverables.some((d) => d.id === 'keep')).toBe(true)
  })
})

describe('保存阶段树', () => {
  const subtree = (open: boolean) => [
    { key: 'ph_1', name: '尽职调查', acceptance: '', open, startDate: '', folders: [], deliverables: [] },
  ]

  it('保存后自动建目录：<办案>/<编号>-<阶段名>，并把 dir 回写落库', async () => {
    apiMock.putContractStages.mockImplementation((_id: number, stages: unknown) => Promise.resolve(stages))
    const { result } = render()
    await waitFor(() => expect(result.current.stageRoot).toBe('3-办案'))
    await act(async () => {
      await result.current.saveStages(subtree(true) as never)
    })
    expect(apiMock.createFolderEntry).toHaveBeenCalledWith('contract', 9, '3-办案', '1-尽职调查')
    // 第二次 PUT 把落点写回去：不然刷新后节点上没 dir，会去改一个不存在的路径
    const lastPut = apiMock.putContractStages.mock.calls.at(-1)![1] as Array<{ dir?: string }>
    expect(lastPut[0]?.dir).toBe('3-办案/1-尽职调查')
  })

  it('律师早就在 Finder 里建了同名但不带编号的目录 → 认领并改成编号式，不重复建', async () => {
    apiMock.getContractStages.mockResolvedValue([
      { key: 'ph_1', name: '尽职调查', acceptance: '', open: false, startDate: '', folders: [], deliverables: [] },
    ])
    apiMock.listFolderEntries.mockImplementation((_kind: string, _id: number, subpath: string) =>
      Promise.resolve(
        subpath === '' ? folderEntries(ROOTS) : subpath === '3-办案' ? folderEntries([{ name: '尽职调查' }]) : folderEntries(),
      ),
    )
    apiMock.putContractStages.mockImplementation((_id: number, stages: unknown) => Promise.resolve(stages))
    const { result } = render()
    await waitFor(() => expect(result.current.tree).toHaveLength(1))
    await act(async () => {
      await result.current.saveStages(result.current.tree)
    })
    expect(apiMock.createFolderEntry).not.toHaveBeenCalled()
    expect(apiMock.renameFolderEntry).toHaveBeenCalledWith('contract', 9, '3-办案/尽职调查', '1-尽职调查')
  })

  it('删掉一个阶段：它留下的空目录顺手删掉', async () => {
    apiMock.getContractStages.mockResolvedValue([
      { key: 'a', name: '尽调', acceptance: '', open: false, startDate: '', folders: [], deliverables: [], dir: '3-办案/1-尽调' },
      { key: 'b', name: '废弃阶段', acceptance: '', open: false, startDate: '', folders: [], deliverables: [], dir: '3-办案/2-废弃' },
    ])
    apiMock.putContractStages.mockImplementation((_id: number, stages: unknown) => Promise.resolve(stages))
    const { result } = render()
    await waitFor(() => expect(result.current.tree).toHaveLength(2))
    const onlyFirst = result.current.tree.filter((n) => n.key === 'a')
    await act(async () => {
      await result.current.saveStages(onlyFirst)
    })
    await waitFor(() => expect(apiMock.deleteFolderEntry).toHaveBeenCalledWith('contract', 9, '3-办案/2-废弃'))
  })

  it('删掉一个阶段：目录里还有文件就绝不删，报出来让律师自己定', async () => {
    apiMock.getContractStages.mockResolvedValue([
      { key: 'a', name: '尽调', acceptance: '', open: false, startDate: '', folders: [], deliverables: [], dir: '3-办案/1-尽调' },
      { key: 'b', name: '废弃阶段', acceptance: '', open: false, startDate: '', folders: [], deliverables: [], dir: '3-办案/2-废弃' },
    ])
    apiMock.putContractStages.mockImplementation((_id: number, stages: unknown) => Promise.resolve(stages))
    apiMock.listFolderEntries.mockImplementation((_kind: string, _id: number, subpath: string) =>
      Promise.resolve(
        subpath === ''
          ? folderEntries(ROOTS)
          : subpath === '3-办案/2-废弃'
            ? folderEntries([], [{ name: '正在改的稿.docx', subpath: '3-办案/2-废弃/正在改的稿.docx' }])
            : folderEntries(),
      ),
    )
    const { result } = render()
    await waitFor(() => expect(result.current.tree).toHaveLength(2))
    await act(async () => {
      await result.current.saveStages(result.current.tree.filter((n) => n.key === 'a'))
    })
    expect(apiMock.deleteFolderEntry).not.toHaveBeenCalled()
    expect(toast.info).toHaveBeenCalledWith('1 个阶段目录里还有文件，已保留', expect.objectContaining({ description: expect.any(String) }))
  })

  it('平铺→嵌套：跨父目录用「复制 + 软删除」搬移，不丢文件', async () => {
    apiMock.getContractStages.mockResolvedValue([
      {
        key: 'a',
        name: '尽调',
        acceptance: '',
        open: false,
        startDate: '',
        folders: [{ key: 'a1', name: '职工安置', acceptance: '', open: false, startDate: '', folders: [], deliverables: [], dir: '3-办案/1.1-职工安置' }],
        deliverables: [],
        dir: '3-办案/1-尽调',
        nest: true,
      },
    ])
    apiMock.putContractStages.mockImplementation((_id: number, stages: unknown) => Promise.resolve(stages))
    apiMock.copyFolderEntry.mockResolvedValue({ subpath: '3-办案/1-尽调/1.1-职工安置', name: '1.1-职工安置' })
    const { result } = render()
    await waitFor(() => expect(result.current.tree).toHaveLength(1))
    await act(async () => {
      await result.current.saveStages(result.current.tree)
    })
    expect(apiMock.copyFolderEntry).toHaveBeenCalledWith('contract', 9, '3-办案/1.1-职工安置', '3-办案/1-尽调')
    // 复制过来名字已对 → 不再 rename；源目录走软删除（移进 _已删除/）
    expect(apiMock.renameFolderEntry).not.toHaveBeenCalled()
    expect(apiMock.deleteFolderEntry).toHaveBeenCalledWith('contract', 9, '3-办案/1.1-职工安置')
  })

  it('编号回收：删掉中间一步，后面的目录跟着改名', async () => {
    apiMock.getContractStages.mockResolvedValue([
      { key: 'a', name: '尽调', acceptance: '', open: false, startDate: '', folders: [], deliverables: [], dir: '3-办案/1-尽调' },
      { key: 'c', name: '文件起草', acceptance: '', open: false, startDate: '', folders: [], deliverables: [], dir: '3-办案/3-文件起草' },
    ])
    apiMock.putContractStages.mockImplementation((_id: number, stages: unknown) => Promise.resolve(stages))
    const { result } = render()
    await waitFor(() => expect(result.current.tree).toHaveLength(2))
    await act(async () => {
      await result.current.saveStages(result.current.tree)
    })
    expect(apiMock.renameFolderEntry).toHaveBeenCalledWith('contract', 9, '3-办案/3-文件起草', '2-文件起草')
    expect(apiMock.createFolderEntry).not.toHaveBeenCalled()
  })

  it('没认到「办案」目录就不建目录（不在合同根下撒编号夹）', async () => {
    apiMock.listFolderEntries.mockImplementation((_kind: string, _id: number, subpath: string) =>
      Promise.resolve(subpath === '' ? folderEntries([{ name: '1-律师资料' }]) : folderEntries()),
    )
    const { result } = render()
    await waitFor(() => expect(result.current.isLoading).toBe(false))
    await act(async () => {
      await result.current.saveStages(subtree(true) as never)
    })
    expect(apiMock.createFolderEntry).not.toHaveBeenCalled()
  })

  it('ownerId 为 null 时只落本地，不发 PUT', async () => {
    const { result } = render('contract', null)
    await act(async () => {
      await result.current.saveStages(subtree(true))
    })
    expect(apiMock.putContractStages).not.toHaveBeenCalled()
    expect(result.current.tree[0]?.open).toBe(true)
  })

  it('成功后 toast 条数、并采用后端返回的树', async () => {
    apiMock.putContractStages.mockResolvedValue(subtree(false).map((n) => ({ ...n, name: '后端改名' })))
    const { result } = render()
    await waitFor(() => expect(result.current.isLoading).toBe(false))
    await act(async () => {
      await result.current.saveStages(subtree(true))
    })
    expect(apiMock.putContractStages).toHaveBeenCalledWith(9, expect.any(Array))
    expect(toast.success).toHaveBeenCalledWith('阶段已保存（1 个）')
    expect(result.current.tree[0]?.name).toBe('后端改名')
  })

  it('后端返回不带 open 时以本地展开态为准（保存不缩回展开行）', async () => {
    apiMock.putContractStages.mockResolvedValue(
      subtree(false).map(({ open: _open, ...rest }) => ({ ...rest, open: false })),
    )
    const { result } = render()
    await waitFor(() => expect(result.current.isLoading).toBe(false))
    await act(async () => {
      await result.current.saveStages(subtree(true))
    })
    // keepOpenState 按 key 把本地的 open=true 搬回服务端最新树
    expect(result.current.tree[0]?.open).toBe(true)
  })

  it('后端返回空树时用本地派生树（端点未上线不丢改动）', async () => {
    apiMock.putContractStages.mockResolvedValue([])
    const { result } = render()
    await waitFor(() => expect(result.current.isLoading).toBe(false))
    await act(async () => {
      await result.current.saveStages(subtree(true))
    })
    expect(toast.success).toHaveBeenCalledWith('阶段已保存（1 个）')
    expect(result.current.tree[0]?.name).toBe('尽职调查')
  })

  it('写回失败时提示「只保存在本页」，并保留本地改动', async () => {
    apiMock.putContractStages.mockRejectedValue(new Error('503'))
    const { result } = render()
    await waitFor(() => expect(result.current.isLoading).toBe(false))
    await act(async () => {
      await result.current.saveStages(subtree(true).map((n) => ({ ...n, name: '本地改名' })))
    })
    expect(toast.error).toHaveBeenCalledWith(
      '阶段只保存在本页，未写入服务器',
      expect.objectContaining({ description: expect.any(String) }),
    )
    expect(result.current.tree[0]?.name).toBe('本地改名')
    expect(result.current.saving).toBe(false)
  })
})

describe('展开/折叠只落本地', () => {
  it('setTreeLocal 只落本地，不发 PUT', async () => {
    const { result } = render()
    await waitFor(() => expect(result.current.isLoading).toBe(false))
    act(() => {
      result.current.setTreeLocal([
        { key: 'ph_1', name: '尽职调查', acceptance: '', open: true, startDate: '', folders: [], deliverables: [] },
      ])
    })
    expect(result.current.tree[0]?.open).toBe(true)
    expect(apiMock.putContractStages).not.toHaveBeenCalled()
  })

  it('refetch 重拉阶段与根目录', async () => {
    const { result } = render()
    await waitFor(() => expect(result.current.isLoading).toBe(false))
    const stagesBefore = apiMock.getContractStages.mock.calls.length
    act(() => {
      result.current.refetch()
    })
    await waitFor(() => expect(apiMock.getContractStages.mock.calls.length).toBeGreaterThan(stagesBefore))
  })
})
