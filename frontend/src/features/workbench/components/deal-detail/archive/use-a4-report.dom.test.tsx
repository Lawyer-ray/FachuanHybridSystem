// @vitest-environment jsdom
/**
 * 「A4 体检」小签的数据源（jsdom）。
 *
 * 钉三件事，都是「不报错但说错话」的类型：
 * ① 还没回来时 `report` 必须是 `null`（不是空对象）——清单行据此决定「先不挂小签」，
 *    给空对象会让每份材料都被判成 A4；
 * ② `byMaterialId` 只按材料 id 建索引，**同一材料重复出现在 non_a4 里以最后一条为准**；
 * ③ query key 带 contractId：换个项目不能命中上一个项目的体检结果（否则项目 A 的
 *    「非 A4」小签会画到项目 B 的材料上）。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({ getArchiveA4Report: vi.fn() }))

vi.mock('../../../api', () => ({ getArchiveA4Report: h.getArchiveA4Report }))

import { archiveA4Key, useArchiveA4Report } from './use-a4-report'

function wrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('archiveA4Key', () => {
  it('key 里带 contractId（换项目不命中上一个项目的体检）', () => {
    expect(archiveA4Key(7)).toEqual(['workbench', 'archive-a4', 7])
    expect(archiveA4Key(8)).not.toEqual(archiveA4Key(7))
  })
})

describe('useArchiveA4Report', () => {
  it('取回前 report 为 null、pending 为 true（不返回空对象骗下游）', () => {
    h.getArchiveA4Report.mockReturnValue(new Promise(() => undefined))
    const { result } = renderHook(() => useArchiveA4Report(1), { wrapper: wrapper() })
    expect(result.current.report).toBeNull()
    expect(result.current.pending).toBe(true)
    expect(result.current.byMaterialId.size).toBe(0)
  })

  it('回来后按 material_id 建索引，清单行可直接查「这份不是 A4」', async () => {
    h.getArchiveA4Report.mockResolvedValue({
      non_a4: [
        { material_id: 3, filename: 'a.pdf', kind: 'pdf', pages: 2, non_a4_pages: 2, sizes: ['612×1008'] },
      ],
      checked: 5,
      unreadable: 0,
    })
    const { result } = renderHook(() => useArchiveA4Report(1), { wrapper: wrapper() })

    await waitFor(() => expect(result.current.pending).toBe(false))
    expect(result.current.report?.checked).toBe(5)
    expect(result.current.byMaterialId.get(3)?.sizes).toEqual(['612×1008'])
    expect(result.current.byMaterialId.get(4)).toBeUndefined()
  })

  it('non_a4 缺字段 / 返回空时给空索引，不抛错', async () => {
    h.getArchiveA4Report.mockResolvedValue({ checked: 0, unreadable: 0 })
    const { result } = renderHook(() => useArchiveA4Report(2), { wrapper: wrapper() })

    await waitFor(() => expect(result.current.pending).toBe(false))
    expect(result.current.byMaterialId.size).toBe(0)
  })
})
