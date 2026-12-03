// @vitest-environment jsdom
/**
 * 续封申请书的两次调用编排（extract → preview → render）。
 *
 * 锁四件事：识别成功进 preview 且记住留痕 id、失败进 error 且清掉进度、
 * 关联案件时 caseId 透传给识别、从历史装载时不重新识别也不再带原件。
 */
import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({
  extractDraftStream: vi.fn(),
  renderDraftAttached: vi.fn(),
  saveBlob: vi.fn(),
}))

vi.mock('../api', () => apiMock)

import { useRenewalDraft } from './use-renewal-draft'
import type { RenewalDraft } from '../types'

function draft(overrides: Partial<RenewalDraft> = {}): RenewalDraft {
  return {
    court_name: '示例人民法院',
    execution_number: '（20XX）示例执恢1号',
    ruling_number: '',
    ruling_date: null,
    applicant: {
      name: '示例申请人',
      client_type: 'legal',
      id_number: '',
      address: '',
      credit_code: '',
      legal_rep: '',
      phone: '',
    },
    respondents: [],
    measures: [],
    facts_paragraph: '',
    missing: [],
    warnings: [],
    degraded: false,
    ...overrides,
  }
}

beforeEach(() => {
  Object.values(apiMock).forEach((fn) => fn.mockReset())
})

describe('useRenewalDraft', () => {
  it('识别成功 → preview，并把 recordId 透传给生成', async () => {
    apiMock.extractDraftStream.mockImplementation(async (_files, onProgress: (p: unknown) => void) => {
      onProgress({ stage: '已读完 1/1 份', percent: 60 })
      return { draft: draft(), recordId: 9 }
    })
    apiMock.renderDraftAttached.mockResolvedValue(new Blob(['x']))

    const { result } = renderHook(() => useRenewalDraft())

    await act(async () => {
      await result.current.extract([new File(['a'], '裁定书.pdf')])
    })

    expect(result.current.phase).toBe('preview')
    expect(result.current.draft?.execution_number).toBe('（20XX）示例执恢1号')
    expect(result.current.progress).toBeNull()

    await act(async () => {
      await result.current.render(result.current.draft as RenewalDraft)
    })

    expect(apiMock.renderDraftAttached).toHaveBeenCalledWith(expect.anything(), expect.any(Array), 9)
    expect(apiMock.saveBlob).toHaveBeenCalledTimes(1)
  })

  it('关联案件时把 caseId 透传给识别（后端靠它把留痕挂到案件上）', async () => {
    apiMock.extractDraftStream.mockResolvedValue({ draft: draft(), recordId: 1 })

    const { result } = renderHook(() => useRenewalDraft())
    await act(async () => {
      await result.current.extract([new File(['a'], 'x.pdf')], 406)
    })

    expect(apiMock.extractDraftStream).toHaveBeenCalledWith(expect.any(Array), expect.any(Function), 406)
  })

  it('识别失败 → error，进度清空、草稿保持为空', async () => {
    apiMock.extractDraftStream.mockRejectedValue(new Error('OCR 失败'))

    const { result } = renderHook(() => useRenewalDraft())

    await act(async () => {
      await result.current.extract([new File(['a'], 'x.pdf')])
    })

    expect(result.current.phase).toBe('error')
    expect(result.current.error).toContain('OCR 失败')
    expect(result.current.progress).toBeNull()
    expect(result.current.draft).toBeNull()
  })

  it('生成失败 → error（草稿保留，可改完再试）', async () => {
    apiMock.extractDraftStream.mockResolvedValue({ draft: draft(), recordId: 1 })
    apiMock.renderDraftAttached.mockRejectedValue(new Error('渲染失败'))

    const { result } = renderHook(() => useRenewalDraft())
    await act(async () => {
      await result.current.extract([new File(['a'], 'x.pdf')])
    })
    await act(async () => {
      await result.current.render(result.current.draft as RenewalDraft)
    })

    expect(result.current.phase).toBe('error')
    expect(result.current.draft).not.toBeNull()
  })

  it('从历史装载：直接进 preview，且生成时不再带原件', async () => {
    apiMock.renderDraftAttached.mockResolvedValue(new Blob(['x']))

    const { result } = renderHook(() => useRenewalDraft())
    act(() => {
      result.current.load(draft({ court_name: '历史法院' }))
    })

    expect(result.current.phase).toBe('preview')
    expect(result.current.draft?.court_name).toBe('历史法院')

    await act(async () => {
      await result.current.render(result.current.draft as RenewalDraft)
    })
    // 历史记录没有 File 对象，附件靠后端从留痕里取
    expect(apiMock.renderDraftAttached).toHaveBeenCalledWith(expect.anything(), [], null)
  })

  it('reset 清空一切', async () => {
    apiMock.extractDraftStream.mockResolvedValue({ draft: draft(), recordId: 1 })

    const { result } = renderHook(() => useRenewalDraft())
    await act(async () => {
      await result.current.extract([new File(['a'], 'x.pdf')])
    })
    act(() => {
      result.current.reset()
    })

    await waitFor(() => expect(result.current.phase).toBe('idle'))
    expect(result.current.draft).toBeNull()
    expect(result.current.error).toBeNull()
  })
})
