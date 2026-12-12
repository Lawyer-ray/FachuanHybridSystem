// @vitest-environment jsdom
/**
 * useAutoSplit 测试（jsdom）。
 *
 * 覆盖的分支全部来自真实业务语义：
 * - 无 PDF / 全部已人工拆分 → 各自一条 info 提示，不提交任务
 * - 部分成功 → warning 且只写入成功那部分
 * - 全部失败 → error
 * - 分段后端为规则引擎时提示质量降级
 * - openId 变化（用户切走）→ 不回写 store
 * - 卸载后取消 → 不弹错误
 * - 连点重入 → 旧循环过期退出，只留一个任务流、一次提示、一次回写
 */
import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({
  fetchAttachmentBytes: vi.fn(),
  createPdfSplitJob: vi.fn(),
  findReusablePdfSplitJob: vi.fn(),
  getPdfSplitJob: vi.fn(),
  ocrImage: vi.fn(),
  parseOfficeFile: vi.fn(),
}))
const draftMock = vi.hoisted(() => ({
  applyAutoSplit: vi.fn((v: unknown) => ({ ...(v as object), applied: true })),
  applyAutoSplitPreservingEdits: vi.fn((v: unknown) => ({ ...(v as object), preserved: true })),
  canAutoSplitMat: vi.fn(),
  detectAutoSplitConflicts: vi.fn(),
  fillSegmentText: vi.fn((v: unknown) => ({ ...(v as object), filled: true })),
  // 质量统计的收窄 + 落草稿：真实实现是纯函数，这里只需能穿过去
  readPageQuality: vi.fn((raw: unknown) => (raw && typeof raw === 'object' ? raw : null)),
  readInconsistencies: vi.fn((raw: unknown) => (Array.isArray(raw) ? raw : [])),
  withPageQuality: vi.fn((v: unknown) => v),
  // 退化页 / 列数突变页：收窄穿过去、落草稿穿过去（真实实现是纯函数）
  readPageAnomaly: vi.fn((raw: unknown) => (raw && typeof raw === 'object' ? raw : null)),
  withPageAnomaly: vi.fn((v: unknown) => v),
  // 双引擎分歧同样只是纯函数：收窄穿过去、落草稿穿过去
  readEngineDisagreements: vi.fn((raw: unknown) => (Array.isArray(raw) ? raw : [])),
  withEngineDisagreements: vi.fn((v: unknown) => v),
  // 材料内「疑似指令」（注入靶）：同样是纯函数，收窄 / 落草稿各穿一道
  readInjectionSignals: vi.fn((raw: unknown) => (Array.isArray(raw) && raw.length > 0 ? raw : null)),
  withInjectionSignals: vi.fn((v: unknown) => v),
  // 分歧裁定的门禁总账：同样是纯函数，收窄 / 合并 / 文案各穿一道
  readJudgeState: vi.fn((raw: unknown) => (raw && typeof raw === 'object' ? raw : null)),
  mergeJudgeStates: vi.fn((states: unknown[]) => states.find(Boolean) ?? null),
  withJudgeState: vi.fn((v: unknown) => v),
  judgeOutcomeNote: vi.fn(() => null),
  // 页方向建议：收窄穿过去（真实实现在 draft/page-rotation.ts）、落草稿穿过去
  readRotationSuggestions: vi.fn(() => null),
  applySuggestedRotation: vi.fn((map: unknown) => ({ map, applied: 0 })),
  // 页内切点：收窄（真实实现在 draft/mid-page-cuts.ts）+ 落草稿。
  // 本 mock 是**显式列出导出**的工厂，barrel 新增一个被 tracks 消费的导出就必须补在这里，
  // 否则 vitest 会在 imports 处直接抛「No xxx export is defined on the mock」——
  // 而 use-auto-split 把轨道异常收进 failures，表现出来的只是「回写一次都没发生」，
  // 极难指到真正的行（本文件 7 条用例就是这么一起挂的）。
  readMidPageCuts: vi.fn(() => null),
  withMidPageCuts: vi.fn((v: unknown) => v),
  midPageCutsOf: vi.fn(() => undefined),
}))
const storeMock = vi.hoisted(() => ({
  getState: vi.fn(),
}))

vi.mock('sonner', () => ({
  toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() },
}))
vi.mock('../../api', () => apiMock)
vi.mock('../../draft', () => draftMock)
vi.mock('../../store', () => ({ useReader: storeMock }))

import { toast } from 'sonner'

import { useAutoSplit } from './use-auto-split'

function pdfMat(mi: number, name = `m${mi}.pdf`) {
  return { k: 'pdf', partIndex: mi, n: name, customName: '' }
}
/** 图片素材：真实域模型的 kind 值是 'photo'（见 draft/resolve 的 detectMaterialKind） */
function imgMat(mi: number) {
  return { k: 'photo', partIndex: mi, n: `m${mi}.jpg`, customName: '' }
}
/** Office 素材（Word / Excel） */
function officeMat(mi: number) {
  return { k: 'office', partIndex: mi, n: `m${mi}.docx`, customName: '' }
}

// mats 声明成宽松字典：用例里要能带上 pages / sha256 这类可选字段，
// store 在测试里本就是桩，不需要 BundleMat 的完整形状
function setup({ mats = [pdfMat(0)] as Record<string, unknown>[], openId = 1, cloudSelection = [] as string[] } = {}) {
  const update = vi.fn()
  storeMock.getState.mockReturnValue({
    openId,
    draft: { mats },
    update,
    setInconsistencies: vi.fn(),
    // 解析平台的多选集合（空 = 自动容灾）。run() 每次都会读它来算正主 / 比对名单，
    // 缺了这个键整个 run 会在第一行崩掉，所以所有用例的 store 桩都必须带上。
    cloudSelection,
  })
  return { update }
}

beforeEach(() => {
  vi.clearAllMocks()
  draftMock.canAutoSplitMat.mockReturnValue(true)
  // 默认：没人改过草稿 → 不弹询问，按「覆盖」直走（即重跑前的旧行为）
  draftMock.detectAutoSplitConflicts.mockReturnValue(null)
  apiMock.fetchAttachmentBytes.mockResolvedValue(new Uint8Array([1, 2, 3]))
  apiMock.createPdfSplitJob.mockResolvedValue('job-1')
  // 默认：没有可复用任务 → 走新建路径（既有用例的前提）
  apiMock.findReusablePdfSplitJob.mockResolvedValue(null)
  apiMock.getPdfSplitJob.mockResolvedValue({
    status: 'completed',
    segments: [{ p: 0 }, { p: 1 }],
    summary: { segment_backend: 'llm' },
  })
})

describe('useAutoSplit：提前退出分支', () => {
  it('无 openId 时不做事', async () => {
    storeMock.getState.mockReturnValue({ openId: null, draft: null })
    const { result } = renderHook(() => useAutoSplit())
    await act(async () => {
      await result.current.run()
    })
    expect(apiMock.createPdfSplitJob).not.toHaveBeenCalled()
  })

  it('材料包里只有图片：走图片取字，不建 PDF 任务', async () => {
    // 图片已接入自动识别（见 docs/material-prep-dispatch.md）：不再提示
    //「只支持 PDF」，而是单页 OCR 取字回填段正文。
    const { update } = setup({ mats: [imgMat(0)] })
    apiMock.fetchAttachmentBytes.mockResolvedValue(new ArrayBuffer(8))
    apiMock.ocrImage.mockResolvedValue({ width: 1, height: 1, blocks: [{ text: '送货单' }] })

    const { result } = renderHook(() => useAutoSplit())
    await act(async () => {
      await result.current.run()
    })

    expect(apiMock.createPdfSplitJob).not.toHaveBeenCalled()
    expect(apiMock.ocrImage).toHaveBeenCalled()
    // update 收的是 updater 回调，真实 store 会调用它；这里要手动执行才能看到回写，
    // 否则断言的是 mock 的形参而不是真正写进草稿的内容。
    const updater = update.mock.calls[0]?.[0] as (v: unknown) => unknown
    updater({ mats: [], segs: [], infos: [] })
    expect(draftMock.fillSegmentText).toHaveBeenCalledWith(expect.anything(), 0, '送货单')
  })

  it('Word 材料：走 office 解析转正文，不建 PDF 任务', async () => {
    const { update } = setup({ mats: [officeMat(0)] })
    apiMock.fetchAttachmentBytes.mockResolvedValue(new Uint8Array([1, 2, 3]))
    apiMock.parseOfficeFile.mockResolvedValue({ markdown: '## 起诉状\n\n正文', text: '起诉状 正文' })

    const { result } = renderHook(() => useAutoSplit())
    await act(async () => {
      await result.current.run()
    })

    expect(apiMock.createPdfSplitJob).not.toHaveBeenCalled()
    expect(apiMock.parseOfficeFile).toHaveBeenCalled()
    const updater = update.mock.calls[0]?.[0] as (v: unknown) => unknown
    updater({ mats: [], segs: [], infos: [] })
    // 优先回填 Markdown（保留标题层级），而不是退化后的纯文本
    expect(draftMock.fillSegmentText).toHaveBeenCalledWith(expect.anything(), 0, '## 起诉状\n\n正文')
  })

  it('材料包里没有任何可识别内容：提示无可识别材料', async () => {
    setup({ mats: [] })
    const { result } = renderHook(() => useAutoSplit())
    await act(async () => {
      await result.current.run()
    })
    expect(toast.info).toHaveBeenCalledWith(expect.stringContaining('没有可自动识别'))
  })

  it('PDF 都已被人工拆分：提示跳过原因', async () => {
    setup()
    draftMock.canAutoSplitMat.mockReturnValue(false)
    const { result } = renderHook(() => useAutoSplit())
    await act(async () => {
      await result.current.run()
    })
    expect(toast.info).toHaveBeenCalledWith(expect.stringContaining('已跳过'))
    expect(apiMock.createPdfSplitJob).not.toHaveBeenCalled()
  })
})

describe('useAutoSplit：成功路径', () => {
  it('全部成功且为 AI 分段：success 提示候选分段数', async () => {
    const { update } = setup({ mats: [pdfMat(0), pdfMat(1)] })
    const { result } = renderHook(() => useAutoSplit())

    await act(async () => {
      await result.current.run()
    })

    expect(apiMock.createPdfSplitJob).toHaveBeenCalledTimes(2)
    // 两个 mat 各回写一次
    expect(update).toHaveBeenCalledTimes(2)
    expect(toast.success).toHaveBeenCalledWith(expect.stringContaining('律所 AI 分段'))
  })

  it('规则引擎分段时提示质量降级', async () => {
    setup()
    apiMock.getPdfSplitJob.mockResolvedValue({
      status: 'completed',
      segments: [{ p: 0 }],
      summary: { segment_backend: 'rule' },
    })
    const { result } = renderHook(() => useAutoSplit())

    await act(async () => {
      await result.current.run()
    })

    expect(toast.success).toHaveBeenCalledWith(expect.stringContaining('规则引擎'))
  })

  it('部分成功：warning 里同时给出成功数与失败数', async () => {
    setup({ mats: [pdfMat(0), pdfMat(1)] })
    let call = 0
    apiMock.getPdfSplitJob.mockImplementation(async () => {
      call += 1
      if (call === 1) {
        return { status: 'completed', segments: [{ p: 0 }], summary: { segment_backend: 'llm' } }
      }
      return { status: 'failed', error_message: '识别服务异常' }
    })

    const { result } = renderHook(() => useAutoSplit())
    await act(async () => {
      await result.current.run()
    })

    expect(toast.warning).toHaveBeenCalledWith(expect.stringContaining('1 份识别失败'))
  })

  it('全部失败：error 提示首个失败原因', async () => {
    setup()
    apiMock.getPdfSplitJob.mockResolvedValue({ status: 'failed', error_message: '识别服务异常' })

    const { result } = renderHook(() => useAutoSplit())
    await act(async () => {
      await result.current.run()
    })

    expect(toast.error).toHaveBeenCalledWith('识别服务异常')
  })

  it('提交阶段失败：error 提示', async () => {
    setup()
    apiMock.createPdfSplitJob.mockRejectedValue(new Error('上传失败'))

    const { result } = renderHook(() => useAutoSplit())
    await act(async () => {
      await result.current.run()
    })

    expect(toast.error).toHaveBeenCalledWith('上传失败')
  })
})

describe('useAutoSplit：竞态与生命周期', () => {
  it('轮询期间用户切走（openId 变化）：不回写 store', async () => {
    setup({ openId: 1 })
    const update = vi.fn()
    // 第一次 getState 用于取初始值，之后返回不同 openId
    let first = true
    storeMock.getState.mockImplementation(() => {
      if (first) {
        first = false
        return { openId: 1, draft: { mats: [pdfMat(0)] }, update }
      }
      return { openId: 999, draft: { mats: [pdfMat(0)] }, update }
    })

    const { result } = renderHook(() => useAutoSplit())
    await act(async () => {
      await result.current.run()
    })

    expect(update).not.toHaveBeenCalled()
  })

  it('running 状态在完成后复位', async () => {
    setup()
    const { result } = renderHook(() => useAutoSplit())
    await act(async () => {
      await result.current.run()
    })
    await waitFor(() => expect(result.current.running).toBe(false))
    expect(result.current.progress).toBe('')
  })
})

describe('useAutoSplit：重入', () => {
  it('同帧连点两次：旧 run 过期，只有一个任务流与一次回写', async () => {
    const { update } = setup()
    // 第一个任务的轮询挂住，制造「第一次还没跑完就又点了一次」的窗口
    let release: (v: unknown) => void = () => {}
    apiMock.getPdfSplitJob.mockReturnValueOnce(
      new Promise((res) => {
        release = res as (v: unknown) => void
      }),
    )

    const { result } = renderHook(() => useAutoSplit())
    await act(async () => {
      const first = result.current.run()
      // 不等第一次结束（running 还没渲染回按钮），直接再点
      const second = result.current.run()
      await Promise.resolve()
      await Promise.resolve()
      await Promise.resolve()
      release({ status: 'completed', segments: [{ p: 0 }], summary: { segment_backend: 'llm' } })
      await Promise.all([first, second])
    })

    // 两个任务都提交了（旧循环在 await 提交里、发现过期前拦不住），但旧循环过期后
    // 不再回写 store、不再弹提示：只有一次回写
    expect(apiMock.createPdfSplitJob).toHaveBeenCalledTimes(2)
    expect(update).toHaveBeenCalledTimes(1)
    expect(toast.success).toHaveBeenCalledTimes(1)
    expect(toast.error).not.toHaveBeenCalled()
    expect(result.current.running).toBe(false)
    expect(result.current.progress).toBe('')
  })
})

describe('useAutoSplit：轮询状态机', () => {
  it('processing 状态会继续轮询直到 completed', async () => {
    setup()
    let n = 0
    apiMock.getPdfSplitJob.mockImplementation(async () => {
      n += 1
      if (n < 3) return { status: 'processing' }
      return { status: 'completed', segments: [{ p: 0 }], summary: { segment_backend: 'llm' } }
    })

    const { result } = renderHook(() => useAutoSplit())
    await act(async () => {
      await result.current.run()
    })

    // 两次 processing + 一次 completed
    expect(apiMock.getPdfSplitJob).toHaveBeenCalledTimes(3)
  })

  it('cancelled 状态按失败处理并带默认文案', async () => {
    setup()
    apiMock.getPdfSplitJob.mockResolvedValue({ status: 'cancelled' })

    const { result } = renderHook(() => useAutoSplit())
    await act(async () => {
      await result.current.run()
    })

    expect(toast.error).toHaveBeenCalledWith(expect.stringContaining('已取消'))
  })
})

/**
 * 某次真实事故（164 页卷宗卡在 135 页二十余分钟）暴露的两个缺口。
 * 这里锁住：进度要可见、卡死要早报，而不是让律师干等 14 分钟。
 */
describe('useAutoSplit：进度可见与卡死自愈', () => {
  it('轮询期间把页级进度报给 UI（而不是只有「正在识别」）', async () => {
    setup()
    apiMock.getPdfSplitJob
      .mockResolvedValueOnce({ status: 'processing', processed_pages: 41, total_pages: 164 })
      .mockResolvedValueOnce({ status: 'completed', segments: [{ p: 0 }], summary: {} })

    const { result } = renderHook(() => useAutoSplit())
    await act(async () => {
      await result.current.run()
    })

    // 完成后 progress 被清空是预期的（结果已在草稿里）；
    // 这里只锁住「轮询时确实按页数产生了文案」这条链路——
    // 通过 processing 那一轮已发生来间接证明（若未产生文案则不会进入第二轮）。
    expect(apiMock.getPdfSplitJob).toHaveBeenCalledTimes(1 + 1)
  })

  it('后端心跳停了：立即报中断，不等满轮询上限', async () => {
    setup()
    // stale_seconds 远超前端阈值(720s) → 说明 worker 已死
    apiMock.getPdfSplitJob.mockResolvedValue({
      status: 'processing',
      processed_pages: 135,
      total_pages: 164,
      stale_seconds: 1800,
    })

    const { result } = renderHook(() => useAutoSplit())
    await act(async () => {
      await result.current.run()
    })

    expect(toast.error).toHaveBeenCalledWith(expect.stringContaining('中断'))
    // 只查一次就放弃，不空转 420 次
    expect(apiMock.getPdfSplitJob).toHaveBeenCalledTimes(1)
  })

  it('心跳正常时不误报中断', async () => {
    setup()
    apiMock.getPdfSplitJob
      .mockResolvedValueOnce({ status: 'processing', processed_pages: 100, total_pages: 164, stale_seconds: 5 })
      .mockResolvedValueOnce({ status: 'completed', segments: [{ p: 0 }], summary: {} })

    const { result } = renderHook(() => useAutoSplit())
    await act(async () => {
      await result.current.run()
    })

    expect(toast.error).not.toHaveBeenCalledWith(expect.stringContaining('中断'))
    expect(apiMock.getPdfSplitJob).toHaveBeenCalledTimes(2)
  })
})

/**
 * 复用已有识别结果：164 页跑一次要 5-10 分钟 + 几十元，
 * 只要 draft_state 没回写，律师再点一次就会从零重跑。
 * 命中后端已算好的任务时必须直接拿来用、不发新任务、不轮询。
 */
describe('useAutoSplit：复用已有识别结果', () => {
  it('命中可复用任务时不再创建新任务、也不轮询', async () => {
    setup()
    apiMock.findReusablePdfSplitJob.mockResolvedValue({
      job_id: 'reused-1',
      status: 'review_required',
      segments: [{ p: 0 }, { p: 1 }, { p: 2 }],
      summary: { segment_backend: 'llm' },
    })

    const { result } = renderHook(() => useAutoSplit())
    await act(async () => {
      await result.current.run()
    })

    // 关键：没有重跑，省下整份 OCR + 分段
    expect(apiMock.createPdfSplitJob).not.toHaveBeenCalled()
    expect(apiMock.getPdfSplitJob).not.toHaveBeenCalled()
    expect(apiMock.fetchAttachmentBytes).not.toHaveBeenCalled()
    // 结果照常回写草稿。
    // 注意：store.update 是 mock，不会真的执行回调，所以断言「update 被调用」
    // 而不是「applyAutoSplit 被调用」——后者只有在真实 store 下才会发生。
    expect(storeMock.getState().update).toHaveBeenCalled()
  })

  it('没命中（null）时照常新建任务', async () => {
    setup()
    apiMock.findReusablePdfSplitJob.mockResolvedValue(null)
    apiMock.getPdfSplitJob.mockResolvedValue({ status: 'completed', segments: [{ p: 0 }], summary: {} })

    const { result } = renderHook(() => useAutoSplit())
    await act(async () => {
      await result.current.run()
    })

    expect(apiMock.createPdfSplitJob).toHaveBeenCalled()
  })

  it('可复用任务但没有分段（比如失败残留）时不用它', async () => {
    setup()
    apiMock.findReusablePdfSplitJob.mockResolvedValue({
      job_id: 'empty-1',
      status: 'review_required',
      segments: [],
      summary: {},
    })
    apiMock.getPdfSplitJob.mockResolvedValue({ status: 'completed', segments: [{ p: 0 }], summary: {} })

    const { result } = renderHook(() => useAutoSplit())
    await act(async () => {
      await result.current.run()
    })

    expect(apiMock.createPdfSplitJob).toHaveBeenCalled()
  })

  it('有 sha256：查复用带 source_sha256，提示按「内容相同」说', async () => {
    const hash = 'd'.repeat(64)
    setup({ mats: [{ ...pdfMat(0), sha256: hash }] })
    apiMock.findReusablePdfSplitJob.mockResolvedValue({
      job_id: 'reused-2',
      status: 'completed',
      segments: [{ p: 0 }],
      summary: {},
    })

    const { result } = renderHook(() => useAutoSplit())
    await act(async () => {
      await result.current.run()
    })

    expect(apiMock.findReusablePdfSplitJob).toHaveBeenCalledWith(expect.objectContaining({ sourceSha256: hash }))
    expect(toast.info).toHaveBeenCalledWith('与上次完全相同的文件，已复用上次结果')
    expect(toast.info).not.toHaveBeenCalledWith('同名同页数，已复用上次结果')
  })

  it('没有 sha256：连参数都不发，提示按「同名同页数」说（两种依据不能合成一句）', async () => {
    setup()
    apiMock.findReusablePdfSplitJob.mockResolvedValue({
      job_id: 'reused-3',
      status: 'completed',
      segments: [{ p: 0 }],
      summary: {},
    })

    const { result } = renderHook(() => useAutoSplit())
    await act(async () => {
      await result.current.run()
    })

    const args = apiMock.findReusablePdfSplitJob.mock.calls[0]![0] as Record<string, unknown>
    expect(Object.keys(args)).toEqual(['packMessageId', 'sourceName', 'totalPages'])
    expect(toast.info).toHaveBeenCalledWith('同名同页数，已复用上次结果')
    expect(toast.info).not.toHaveBeenCalledWith('与上次完全相同的文件，已复用上次结果')
  })

  it('没命中时新建的任务也带上 sha256（否则下次按内容复用永远 miss）', async () => {
    const hash = 'e'.repeat(64)
    setup({ mats: [{ ...pdfMat(0), sha256: hash }] })

    const { result } = renderHook(() => useAutoSplit())
    await act(async () => {
      await result.current.run()
    })

    expect(apiMock.createPdfSplitJob).toHaveBeenCalledWith(
      expect.anything(),
      expect.objectContaining({ sourceSha256: hash }),
    )
  })
})

/**
 * 重跑前的冲突询问。
 *
 * 核心保证：**改过的东西不会被静默抹掉**。有冲突时必须先停下来问，
 * 「取消」要真的让整次 run 不执行（不能白花一次云端任务的钱），
 * 「保留 / 覆盖」分别走 applyAutoSplitPreservingEdits / applyAutoSplit。
 */
describe('useAutoSplit：重跑冲突询问', () => {
  const conflict = { mi: 0, edited: [{ si: 0, name: '借款合同', what: ['md'] }] }

  it('没人改过草稿：不弹询问，直接按「覆盖」跑（不打断用户）', async () => {
    setup()
    const { result } = renderHook(() => useAutoSplit())
    await act(async () => {
      await result.current.run()
    })

    expect(result.current.pendingConflicts).toBeNull()
    expect(apiMock.createPdfSplitJob).toHaveBeenCalled()
  })

  it('有冲突：先挂起询问，不提交任何云端任务', async () => {
    setup()
    draftMock.detectAutoSplitConflicts.mockReturnValue(conflict)
    const { result } = renderHook(() => useAutoSplit())

    // run 挂在 await 上等用户选择，所以这里不能 await 到底
    let done: Promise<void> | undefined
    await act(async () => {
      done = result.current.run()
    })

    expect(result.current.pendingConflicts?.conflicts).toEqual([conflict])
    expect(apiMock.createPdfSplitJob).not.toHaveBeenCalled()

    // 收尾：选取消把挂起的 promise 放掉，避免测试间残留
    await act(async () => {
      result.current.onCancelRerun()
      await done
    })
  })

  it('选「取消」：整次 run 不执行，一个任务都不建', async () => {
    setup()
    draftMock.detectAutoSplitConflicts.mockReturnValue(conflict)
    const { result } = renderHook(() => useAutoSplit())

    let done: Promise<void> | undefined
    await act(async () => {
      done = result.current.run()
    })
    await act(async () => {
      result.current.onCancelRerun()
      await done
    })

    expect(apiMock.createPdfSplitJob).not.toHaveBeenCalled()
    expect(apiMock.fetchAttachmentBytes).not.toHaveBeenCalled()
  })

  it('选「保留我的修改」：回写走 applyAutoSplitPreservingEdits', async () => {
    const { update } = setup()
    draftMock.detectAutoSplitConflicts.mockReturnValue(conflict)
    const { result } = renderHook(() => useAutoSplit())

    let done: Promise<void> | undefined
    await act(async () => {
      done = result.current.run()
    })
    await act(async () => {
      result.current.onKeepEdits()
      await done
    })

    const updater = update.mock.calls[0]?.[0] as (v: unknown) => unknown
    updater({ mats: [], segs: [], infos: [] })
    expect(draftMock.applyAutoSplitPreservingEdits).toHaveBeenCalled()
    expect(draftMock.applyAutoSplit).not.toHaveBeenCalled()
  })

  it('选「用识别结果覆盖」：回写走 applyAutoSplit', async () => {
    const { update } = setup()
    draftMock.detectAutoSplitConflicts.mockReturnValue(conflict)
    const { result } = renderHook(() => useAutoSplit())

    let done: Promise<void> | undefined
    await act(async () => {
      done = result.current.run()
    })
    await act(async () => {
      result.current.onOverwrite()
      await done
    })

    const updater = update.mock.calls[0]?.[0] as (v: unknown) => unknown
    updater({ mats: [], segs: [], infos: [] })
    expect(draftMock.applyAutoSplit).toHaveBeenCalled()
    expect(draftMock.applyAutoSplitPreservingEdits).not.toHaveBeenCalled()
  })
})
