// @vitest-environment jsdom
/**
 * 证据写操作的成功路径锁定（jsdom + react-query）。
 *
 * 四条 mutation 的 onSuccess 骨架相同，差别只在「打哪个端点、传什么参数」；
 * 共同点「成功后要失效哪几把 key」才是这里要钉的：明细一变，清单详情、案件清单
 * 摘要、体检结论三处都会变，漏一把就会出现「表格已更新、左边清单还显示旧条数」
 * 或「体检还挂着已经修好的问题」。
 *
 * 失效参数直接看 `invalidateQueries` 的调用：invalidate 只标脏、有活跃观察者
 * 才重拉，光断言缓存数据会漏掉「该刷的没刷」。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../api', () => ({
  createEvidenceItem: vi.fn(),
  updateEvidenceItem: vi.fn(),
  deleteEvidenceItem: vi.fn(),
  uploadEvidenceItemFile: vi.fn(),
}))

import * as api from '../api'
import { evidenceKeys } from './query-keys'
import { useEvidenceMutations } from './use-evidence-mutations'

const mocks = {
  create: vi.mocked(api.createEvidenceItem),
  update: vi.mocked(api.updateEvidenceItem),
  delete: vi.mocked(api.deleteEvidenceItem),
  upload: vi.mocked(api.uploadEvidenceItemFile),
}

const scope = { caseId: 7, listId: 3 }
const expectedKeys = [evidenceKeys.list(scope.listId), evidenceKeys.caseLists(scope.caseId), evidenceKeys.audit(scope.listId)]

let client: QueryClient
let wrapper: ({ children }: { children: ReactNode }) => ReactNode

beforeEach(() => {
  vi.clearAllMocks()
  client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  vi.spyOn(client, 'invalidateQueries').mockResolvedValue()
})

/** 某个 key 是否被 invalidate 过（数组精确相等，避免前缀命中冒充） */
function invalidated(key: readonly unknown[]): boolean {
  return vi
    .mocked(client.invalidateQueries)
    .mock.calls.some(
      ([filters]) => JSON.stringify((filters as { queryKey?: unknown })?.queryKey) === JSON.stringify(key),
    )
}

/** 三把 key 一把不少、也不多刷别的 */
function expectThreeKeysInvalidated() {
  for (const key of expectedKeys) {
    expect(invalidated(key), `缺少 ${JSON.stringify(key)} 的失效`).toBe(true)
  }
  expect(client.invalidateQueries).toHaveBeenCalledTimes(3)
}

describe('useEvidenceMutations：成功后失效三把 key', () => {
  it('createItem：在清单下新建后失效 list / caseLists / audit', async () => {
    mocks.create.mockResolvedValue({} as never)
    const { result } = renderHook(() => useEvidenceMutations(scope), { wrapper })

    await act(async () => {
      await result.current.createItem.mutateAsync({ name: '借条', purpose: '证明借款合意' })
    })

    expect(mocks.create).toHaveBeenCalledWith(scope.listId, { name: '借条', purpose: '证明借款合意' })
    expectThreeKeysInvalidated()
  })

  it('updateItem：PATCH 明细后失效 list / caseLists / audit', async () => {
    mocks.update.mockResolvedValue({} as never)
    const { result } = renderHook(() => useEvidenceMutations(scope), { wrapper })

    await act(async () => {
      await result.current.updateItem.mutateAsync({ itemId: 11, patch: { original_location: '卷宗第 4 盒' } })
    })

    expect(mocks.update).toHaveBeenCalledWith(11, { original_location: '卷宗第 4 盒' })
    expectThreeKeysInvalidated()
  })

  it('deleteItem：删除明细后失效 list / caseLists / audit', async () => {
    mocks.delete.mockResolvedValue(undefined)
    const { result } = renderHook(() => useEvidenceMutations(scope), { wrapper })

    await act(async () => {
      await result.current.deleteItem.mutateAsync(11)
    })

    expect(mocks.delete).toHaveBeenCalledWith(11)
    expectThreeKeysInvalidated()
  })

  it('uploadItemFile：传文件后失效 list / caseLists / audit（页数与名称也会变）', async () => {
    mocks.upload.mockResolvedValue({} as never)
    const { result } = renderHook(() => useEvidenceMutations(scope), { wrapper })
    const file = new File(['x'], '借条.pdf', { type: 'application/pdf' })

    await act(async () => {
      await result.current.uploadItemFile.mutateAsync({ itemId: 11, file })
    })

    expect(mocks.upload).toHaveBeenCalledWith(11, file)
    expectThreeKeysInvalidated()
  })
})
