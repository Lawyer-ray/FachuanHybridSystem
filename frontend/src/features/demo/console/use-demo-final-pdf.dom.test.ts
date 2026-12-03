// @vitest-environment jsdom
/**
 * 第 15 步 Final 案卷 PDF 的取件 hook（预取 → 复用 → 卸载 revoke）。
 *
 * ## 为什么这些断言值得存在
 *
 * 这块逻辑只有三段，但每一段踩了都是现场事故：
 *
 * 1. **翻到 final-pdf 那一步才预取**：整卷 1MB，开场就下会拖慢控制台首屏；
 *    在别的步骤上预取等于白花带宽。
 * 2. **同一份 blob URL 复用**：`openFinalPdf()` 每次都新取一份，就会在内存里
 *    叠出一堆没人释放的 1MB blob（演示要连开两场）。
 * 3. **卸载时 revoke，而且只 revoke 已存在的那个**：不 revoke 是内存泄漏；
 *    对空值 revoke 会在某些浏览器里抛错，把跳转前的那一帧也带走。
 * 4. **组件已卸载/换步之后迟到的响应不许写 state**：否则切走再切回会闪回旧卷宗。
 */

import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from 'vitest'

import { useDemoFinalPdf } from './use-demo-final-pdf'

/** 后端取件口：单测里一律 mock，不联网 */
const demoApi = vi.hoisted(() => ({ fetchFinalArchivePdfUrl: vi.fn() }))
vi.mock('./demo-api', () => ({ fetchFinalArchivePdfUrl: demoApi.fetchFinalArchivePdfUrl }))

const BLOB = 'blob:final-archive-pdf'

/** 手动控制 resolve/reject 时刻，复现「响应迟到」 */
function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

/** jsdom 没有实现 createObjectURL/revokeObjectURL，这里补一个可断言的替身 */
let revokeObjectURL: Mock<(url: string) => void>

beforeEach(() => {
  revokeObjectURL = vi.fn<(url: string) => void>()
  URL.revokeObjectURL = revokeObjectURL
  demoApi.fetchFinalArchivePdfUrl.mockResolvedValue(BLOB)
  vi.spyOn(window, 'open').mockImplementation(() => null)
})

afterEach(() => {
  vi.restoreAllMocks()
  vi.clearAllMocks()
})

describe('useDemoFinalPdf：预取时机', () => {
  it('没翻到 final-pdf 这一步就不取（1MB 卷宗不该在开场下）', async () => {
    const { result } = renderHook(() => useDemoFinalPdf('oa'))
    await act(async () => {})
    expect(demoApi.fetchFinalArchivePdfUrl).not.toHaveBeenCalled()
    expect(result.current.finalPdfUrl).toBeNull()
  })

  it('翻到 final-pdf 才预取，成功后把 blob URL 交出去', async () => {
    const { result } = renderHook(() => useDemoFinalPdf('final-pdf'))
    await waitFor(() => expect(result.current.finalPdfUrl).toBe(BLOB))
    expect(demoApi.fetchFinalArchivePdfUrl).toHaveBeenCalledTimes(1)
  })

  it('后端取不到（null）：保持 null，不当成空字符串 URL 去渲染', async () => {
    demoApi.fetchFinalArchivePdfUrl.mockResolvedValue(null)
    const { result } = renderHook(() => useDemoFinalPdf('final-pdf'))
    await act(async () => {})
    expect(demoApi.fetchFinalArchivePdfUrl).toHaveBeenCalledTimes(1)
    expect(result.current.finalPdfUrl).toBeNull()
  })

  it('已经拿到过 URL 后再回到这一步：复用 ref，不重复下载', async () => {
    const { result, rerender } = renderHook(({ subview }) => useDemoFinalPdf(subview), {
      initialProps: { subview: 'final-pdf' },
    })
    await waitFor(() => expect(result.current.finalPdfUrl).toBe(BLOB))

    rerender({ subview: 'oa' })
    rerender({ subview: 'final-pdf' })
    await act(async () => {})
    expect(demoApi.fetchFinalArchivePdfUrl).toHaveBeenCalledTimes(1)
    expect(result.current.finalPdfUrl).toBe(BLOB)
  })

  it('取件途中就切走了：迟到的 URL 不许写进 state（切回来不闪旧卷宗）', async () => {
    const slow = deferred<string | null>()
    demoApi.fetchFinalArchivePdfUrl.mockReturnValue(slow.promise)
    const { result, unmount } = renderHook(() => useDemoFinalPdf('final-pdf'))

    unmount()
    await act(async () => {
      slow.resolve(BLOB)
    })
    expect(result.current.finalPdfUrl).toBeNull()
  })
})

describe('useDemoFinalPdf：blob URL 生命周期', () => {
  it('卸载时把已取到的 blob 还回去', async () => {
    const { result, unmount } = renderHook(() => useDemoFinalPdf('final-pdf'))
    await waitFor(() => expect(result.current.finalPdfUrl).toBe(BLOB))

    unmount()
    expect(revokeObjectURL).toHaveBeenCalledWith(BLOB)
  })

  it('没取到任何 URL 时卸载：不做空 revoke（某些浏览器会抛）', async () => {
    demoApi.fetchFinalArchivePdfUrl.mockResolvedValue(null)
    const { unmount } = renderHook(() => useDemoFinalPdf('final-pdf'))
    await act(async () => {})

    unmount()
    expect(revokeObjectURL).not.toHaveBeenCalled()
  })
})

describe('useDemoFinalPdf：openFinalPdf', () => {
  it('还没预取就点「打开」：现取一份再新窗口打开', async () => {
    const { result } = renderHook(() => useDemoFinalPdf('oa'))

    await act(async () => {
      await result.current.openFinalPdf()
    })
    expect(demoApi.fetchFinalArchivePdfUrl).toHaveBeenCalledTimes(1)
    expect(window.open).toHaveBeenCalledWith(BLOB, '_blank', 'noopener,noreferrer')
    expect(result.current.finalPdfUrl).toBe(BLOB)
  })

  it('已经预取过：直接复用，不再下载第二次', async () => {
    const { result } = renderHook(() => useDemoFinalPdf('final-pdf'))
    await waitFor(() => expect(result.current.finalPdfUrl).toBe(BLOB))

    await act(async () => {
      await result.current.openFinalPdf()
    })
    expect(demoApi.fetchFinalArchivePdfUrl).toHaveBeenCalledTimes(1)
    expect(window.open).toHaveBeenCalledWith(BLOB, '_blank', 'noopener,noreferrer')
  })

  it('取不到 URL：什么都不打开（不开一个空白窗口）', async () => {
    demoApi.fetchFinalArchivePdfUrl.mockResolvedValue(null)
    const { result } = renderHook(() => useDemoFinalPdf('oa'))

    await act(async () => {
      await result.current.openFinalPdf()
    })
    expect(window.open).not.toHaveBeenCalled()
    expect(result.current.finalPdfUrl).toBeNull()
  })
})
