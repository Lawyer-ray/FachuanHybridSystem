// @vitest-environment jsdom
/**
 * 续封两次调用编排的**竞态**与文件名兜底（与 `use-renewal-draft.dom.test.tsx` 互补）。
 *
 * 为什么这些断言值得存在：`sessionRef` 那四个 `if (session !== sessionRef.current) return`
 * 是纯防御代码，平时一行都不执行——但律师连点两次上传（真机上很常见：第一份没反应就再点）
 * 时它们决定「屏幕上最后是哪一份草稿」。若失守，先发的请求后到就会用**旧草稿**覆盖
 * 律师正在核对的新草稿，改完生成出来是另一份文书的续封书；同理「生成」与「装载历史」
 * 交叉时，晚到的渲染结果会把别的文书下载下来。这类错没有任何报错，只能靠这里钉住。
 *
 * 另外锁一句文件名：申请人没认出来时兜底成「申请人」，不能让文件名出现空括号
 * （律师靠文件名在下载目录里认文书）。
 */
import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({
  extractDraftStream: vi.fn(),
  renderDraftAttached: vi.fn(),
  saveBlob: vi.fn(),
}))

vi.mock('../api', () => apiMock)

import type { RenewalDraft } from '../types'

import { useRenewalDraft } from './use-renewal-draft'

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

const aFile = () => new File(['a'], '裁定书.pdf')

beforeEach(() => {
  Object.values(apiMock).forEach((fn) => fn.mockReset())
})

describe('useRenewalDraft：先发的请求不许覆盖后发的', () => {
  it('第二次上传先完成时，第一次的进度与草稿都被丢弃', async () => {
    let staleProgress!: (progress: { stage: string; percent: number }) => void
    let releaseStale!: (value: { draft: RenewalDraft; recordId: number }) => void
    apiMock.extractDraftStream
      .mockImplementationOnce((_files: File[], onProgress: (p: { stage: string; percent: number }) => void) => {
        staleProgress = onProgress
        return new Promise((resolve) => {
          releaseStale = resolve
        })
      })
      .mockImplementationOnce(async () => ({ draft: draft({ court_name: '第二份法院' }), recordId: 2 }))

    const { result } = renderHook(() => useRenewalDraft())

    let staleCall!: Promise<void>
    act(() => {
      staleCall = result.current.extract([aFile()])
    })
    await act(async () => {
      await result.current.extract([aFile()])
    })
    expect(result.current.draft?.court_name).toBe('第二份法院')

    // 第一份的流式进度晚到：它的阶段文案不许盖掉当前这份
    await act(async () => {
      staleProgress({ stage: '已读完 1/1 份（旧）', percent: 88 })
      releaseStale({ draft: draft({ court_name: '第一份法院' }), recordId: 1 })
      await staleCall
    })

    expect(result.current.draft?.court_name).toBe('第二份法院')
    expect(result.current.progress).toBeNull()
    expect(result.current.phase).toBe('preview')
  })

  it('第二次上传已成功时，第一次的失败不许把界面打成错误态', async () => {
    let rejectStale!: (err: Error) => void
    apiMock.extractDraftStream
      .mockImplementationOnce(() => new Promise((_resolve, reject) => {
        rejectStale = reject
      }))
      .mockImplementationOnce(async () => ({ draft: draft({ court_name: '第二份法院' }), recordId: 2 }))

    const { result } = renderHook(() => useRenewalDraft())

    let staleCall!: Promise<void>
    act(() => {
      staleCall = result.current.extract([aFile()])
    })
    await act(async () => {
      await result.current.extract([aFile()])
    })

    await act(async () => {
      rejectStale(new Error('OCR 超时'))
      await staleCall
    })

    expect(result.current.phase).toBe('preview')
    expect(result.current.error).toBeNull()
    expect(result.current.draft?.court_name).toBe('第二份法院')
  })

  it('第二次生成先完成时，第一次的渲染结果不许再触发一次下载', async () => {
    apiMock.extractDraftStream.mockResolvedValue({ draft: draft(), recordId: 1 })
    let releaseStale!: (blob: Blob) => void
    apiMock.renderDraftAttached
      .mockImplementationOnce(() => new Promise<Blob>((resolve) => {
        releaseStale = resolve
      }))
      .mockImplementationOnce(async () => new Blob(['second']))

    const { result } = renderHook(() => useRenewalDraft())
    await act(async () => {
      await result.current.extract([aFile()])
    })

    const current = result.current.draft as RenewalDraft
    let staleCall!: Promise<void>
    act(() => {
      staleCall = result.current.render(current)
    })
    await act(async () => {
      await result.current.render(current)
    })
    await waitFor(() => expect(apiMock.saveBlob).toHaveBeenCalledTimes(1))

    await act(async () => {
      releaseStale(new Blob(['first']))
      await staleCall
    })

    // 只下载后发的那一份：晚到的旧渲染结果被丢弃
    expect(apiMock.saveBlob).toHaveBeenCalledTimes(1)
    expect(result.current.phase).toBe('preview')
  })

  it('第二次生成已成功时，第一次的渲染失败不许把界面打成错误态', async () => {
    apiMock.extractDraftStream.mockResolvedValue({ draft: draft(), recordId: 1 })
    let rejectStale!: (err: Error) => void
    apiMock.renderDraftAttached
      .mockImplementationOnce(() => new Promise<Blob>((_resolve, reject) => {
        rejectStale = reject
      }))
      .mockImplementationOnce(async () => new Blob(['second']))

    const { result } = renderHook(() => useRenewalDraft())
    await act(async () => {
      await result.current.extract([aFile()])
    })

    const current = result.current.draft as RenewalDraft
    let staleCall!: Promise<void>
    act(() => {
      staleCall = result.current.render(current)
    })
    await act(async () => {
      await result.current.render(current)
    })

    await act(async () => {
      rejectStale(new Error('模板渲染失败'))
      await staleCall
    })

    expect(result.current.phase).toBe('preview')
    expect(result.current.error).toBeNull()
  })

  it('从历史装载也会作废在飞的识别（装载的草稿不许被识别结果顶掉）', async () => {
    let releaseStale!: (value: { draft: RenewalDraft; recordId: number }) => void
    apiMock.extractDraftStream.mockImplementationOnce(() => new Promise((resolve) => {
      releaseStale = resolve
    }))

    const { result } = renderHook(() => useRenewalDraft())
    let staleCall!: Promise<void>
    act(() => {
      staleCall = result.current.extract([aFile()])
    })
    act(() => {
      result.current.load(draft({ court_name: '历史法院' }))
    })

    await act(async () => {
      releaseStale({ draft: draft({ court_name: '在飞的识别结果' }), recordId: 3 })
      await staleCall
    })

    expect(result.current.draft?.court_name).toBe('历史法院')
    expect(result.current.phase).toBe('preview')
  })
})

describe('useRenewalDraft：下载文件名的兜底', () => {
  it('申请人没认出来时文件名用「申请人」，不出现空括号', async () => {
    apiMock.extractDraftStream.mockResolvedValue({
      draft: draft({ applicant: { ...draft().applicant, name: '   ' } }),
      recordId: 1,
    })
    apiMock.renderDraftAttached.mockResolvedValue(new Blob(['x']))

    const { result } = renderHook(() => useRenewalDraft())
    await act(async () => {
      await result.current.extract([aFile()])
    })
    await act(async () => {
      await result.current.render(result.current.draft as RenewalDraft)
    })

    const filename = apiMock.saveBlob.mock.calls[0]?.[1] as string
    expect(filename).toMatch(/^续封申请书（申请人）V1_\d{8}\.docx$/)
  })
})
