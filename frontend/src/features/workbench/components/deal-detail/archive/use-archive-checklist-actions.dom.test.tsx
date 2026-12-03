// @vitest-environment jsdom
/**
 * `useArchiveActions` 里 `use-archive-checklist.test.tsx` 还没铺到的那些动作：
 * 单项重出 / 工作日记 / 导出规则 / 重置重同步 / 监督卡检测，以及「提交归档到 OA」的整条状态机。
 *
 * 为什么值得钉（全是「不报错但说错话」的类型）：
 * ① 单项生成 `success=false` 必须当场抛错：它和整批生成不同，回执里只有一条 `error`，
 *    吞掉就等于告诉律师「已重新生成」，而盘上那份其实是旧的；
 * ② 监督卡「没找到」不能报成功：`found=false` 才是判据，`error` 只是原因，报成功会让必填项空着；
 * ③ `submitToOA` **只传 Final PDF 一个文件**：重复传散件会让 OA 收到一堆散件；
 * ④ 会话没建出来（后端没给 id）不许假装成功，状态要原样落进界面；
 * ⑤ 轮询要认终态、要容忍网络抖动（10 次宽限、成功一次归零）、打满 450 拍要报超时，
 *    并且**组件卸载后立刻停**（抽屉关了还在后台拉一晚上会话是真实事故）。
 */
import { type ReactNode } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../../../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../../api')>()
  return {
    ...actual,
    getArchiveChecklist: vi.fn(),
    getArchiveProducts: vi.fn(),
    generateArchiveFolder: vi.fn(),
    getArchiveA4Report: vi.fn(),
    generateArchiveItemDoc: vi.fn(),
    generateWorkLogContent: vi.fn(),
    exportArchiveRulesCode: vi.fn(),
    resetAndResyncCaseMaterials: vi.fn(),
    detectSupervisionCard: vi.fn(),
    applyArchive: vi.fn(),
    getArchiveSession: vi.fn(),
  }
})
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

import { toast } from 'sonner'

import type { GenerateSingleDocResult, OAArchiveSession } from '../../../api'

import {
  applyArchive,
  detectSupervisionCard,
  generateArchiveFolder,
  exportArchiveRulesCode,
  generateArchiveItemDoc,
  generateWorkLogContent,
  getArchiveA4Report,
  getArchiveChecklist,
  getArchiveProducts,
  getArchiveSession,
  resetAndResyncCaseMaterials,
} from '../../../api'
import { useArchiveActions } from './use-archive-checklist'

const CONTRACT = 448
/** 与源文件里的 OA 轮询节奏同口径（未导出，改源文件时这里必须跟着改） */
const OA_TICK_MS = 2000
const OA_MAX_QUERY_ERRORS = 10
const OA_MAX_POLLS = 450

const FINAL_PATH = '/media/demo/归档文件夹/5-Final案卷材料（甲）_20261203.pdf'

/** 盘上已经有一份 19 页整卷（＝演示库 project 8 的真实形态） */
const WITH_FINAL_PDF = {
  has_folder: true,
  archive_dir: '/media/demo/归档文件夹',
  is_cloud: false,
  files: [
    { name: '1-案卷封面（甲）_20261203.docx', size_bytes: 14414, is_final_pdf: false, modified_at: null },
    {
      name: '5-Final案卷材料（甲）_20261203.pdf',
      size_bytes: 1035844,
      is_final_pdf: true,
      modified_at: '2026-12-03T12:50:00+08:00',
    },
  ],
  final_pdf_name: '5-Final案卷材料（甲）_20261203.pdf',
  final_pdf_page_count: 19,
  final_pdf_size_bytes: 1035844,
  final_pdf_modified_at: '2026-12-03T12:50:00+08:00',
}

/** 盘上还没有归档文件夹 */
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

function setup() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={qc}>{children}</QueryClientProvider>
  )
  return renderHook(() => useArchiveActions(CONTRACT), { wrapper })
}

/** 只冲微任务不推进时间（让「立即执行的第一拍」落地） */
async function flush() {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(0)
  })
}

const advance = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms))

beforeEach(() => {
  // reset 而不是 clear：各用例用 mockResolvedValueOnce 排了队列，残留的 once 会漏到下一个用例
  vi.resetAllMocks()
  vi.mocked(getArchiveProducts).mockResolvedValue(WITH_FINAL_PDF)
  vi.mocked(getArchiveChecklist).mockResolvedValue({
    archive_category: 'nonlitigation',
    archive_category_label: '非诉',
    compact_archive: false,
    items: [],
    completed_count: 0,
    total_count: 0,
    required_completed_count: 0,
    required_total_count: 0,
    completion_percentage: 0,
  })
  vi.mocked(getArchiveA4Report).mockResolvedValue({
    checked: 0,
    unreadable: 0,
    total_pages: 0,
    non_a4_pages: 0,
    non_a4: [],
  })
})
afterEach(() => vi.useRealTimers())

describe('整批生成：回包缺字段时的兜底', () => {
  // 回包里 `generated_docs` 是可选的。丢掉兜底就会当场报「已生成 undefined 份归档文书」——
  // 而这句话正好是律师用来判断「要不要再点一次生成」的唯一依据。
  it('回包没带 generated_docs 时报 0 份，不是 undefined 份', async () => {
    vi.mocked(generateArchiveFolder).mockResolvedValue({ success: true, warnings: [] } as never)
    const { result } = setup()

    await act(() => result.current.generateFolder())
    expect(toast.success).toHaveBeenCalledWith('已生成 0 份归档文书', { duration: 6000 })
  })
})

describe('单项重出模板文书', () => {
  it('成功时按清单项名字报「已重新生成」，busy 槽位是这个项的 code', async () => {
    let release!: (v: GenerateSingleDocResult) => void
    vi.mocked(generateArchiveItemDoc).mockReturnValue(
      new Promise<GenerateSingleDocResult>((r) => {
        release = r
      }),
    )
    const { result } = setup()

    let pending!: Promise<void>
    act(() => {
      pending = result.current.generateItem('judgment', '民事判决书')
    })
    // 一个字符串同时做「谁在跑」与「谁禁用」：粒度必须是清单项，否则整排按钮一起灰
    expect(result.current.busy).toBe('generate:judgment')

    await act(async () => {
      release({ success: true, template_subtype: null, filename: 'a.docx', material_id: 9, error: null })
      await pending
    })
    expect(generateArchiveItemDoc).toHaveBeenCalledWith(CONTRACT, 'judgment')
    expect(toast.success).toHaveBeenCalledWith('已重新生成「民事判决书」', { duration: 6000 })
  })

  it('success=false 时抛错并上屏后端原因（不能报「已重新生成」）', async () => {
    vi.mocked(generateArchiveItemDoc).mockResolvedValue({
      success: false,
      template_subtype: null,
      filename: null,
      material_id: null,
      error: '模板缺失：民事判决书',
    })
    const { result } = setup()

    await act(() => result.current.generateItem('judgment', '民事判决书'))
    expect(toast.error).toHaveBeenCalledWith('模板缺失：民事判决书', { duration: 8000 })
    expect(toast.success).not.toHaveBeenCalled()
  })

  it('success=false 且后端没给原因时用兜底文案', async () => {
    vi.mocked(generateArchiveItemDoc).mockResolvedValue({
      success: false,
      template_subtype: null,
      filename: null,
      material_id: null,
      error: null,
    })
    const { result } = setup()

    await act(() => result.current.generateItem('judgment', '民事判决书'))
    expect(toast.error).toHaveBeenCalledWith('生成失败', { duration: 8000 })
  })
})

describe('工作日记正文', () => {
  it('is_real 决定话术：真日志 ≠ 按服务期编的', async () => {
    const { result } = setup()

    vi.mocked(generateWorkLogContent).mockResolvedValue({ success: true, content_preview: '', is_real: true })
    await act(() => result.current.generateWorkLog())
    expect(toast.success).toHaveBeenCalledWith('已用本案真实日志生成工作日记内容', { duration: 6000 })

    vi.mocked(generateWorkLogContent).mockResolvedValue({ success: true, content_preview: '', is_real: false })
    await act(() => result.current.generateWorkLog())
    expect(toast.success).toHaveBeenCalledWith('已按服务期生成工作日记内容', { duration: 6000 })
  })
})

describe('导出规则 / 重置重同步', () => {
  it('后端文案优先，缺了才用本地兜底（条数必须来自回包，不能本地数）', async () => {
    const { result } = setup()

    vi.mocked(exportArchiveRulesCode).mockResolvedValue({
      success: true,
      message: '已导出到 /tmp/rules.py',
      rule_count: 12,
      category_count: 4,
      path: '/tmp/rules.py',
    })
    await act(() => result.current.exportRules())
    expect(toast.success).toHaveBeenCalledWith('已导出到 /tmp/rules.py', { duration: 6000 })

    vi.mocked(exportArchiveRulesCode).mockResolvedValue({
      success: true,
      message: '',
      rule_count: 12,
      category_count: 4,
      path: null,
    })
    await act(() => result.current.exportRules())
    expect(toast.success).toHaveBeenCalledWith('已导出 12 条规则', { duration: 6000 })

    vi.mocked(resetAndResyncCaseMaterials).mockResolvedValue({
      success: true,
      message: '已重建 7 个文件',
      synced_count: 7,
    })
    await act(() => result.current.resetResync())
    expect(resetAndResyncCaseMaterials).toHaveBeenCalledWith(CONTRACT)
    expect(toast.success).toHaveBeenCalledWith('已重建 7 个文件', { duration: 6000 })

    vi.mocked(resetAndResyncCaseMaterials).mockResolvedValue({ success: true, message: '', synced_count: 8 })
    await act(() => result.current.resetResync())
    expect(toast.success).toHaveBeenCalledWith('重置并重新同步完成，8 个文件', { duration: 6000 })
  })
})

describe('监督卡检测：found 才是判据', () => {
  it('找到并给了页码 → 报页码', async () => {
    vi.mocked(detectSupervisionCard).mockResolvedValue({
      success: true,
      found: true,
      page_number: 7,
      material_id: 31,
      error: null,
    })
    const { result } = setup()
    await act(() => result.current.detectSupervisionCard())
    expect(toast.success).toHaveBeenCalledWith('已识别监督卡（第 7 页）', { duration: 6000 })
  })

  it('找到但读不出页码 → 只报「已识别」', async () => {
    vi.mocked(detectSupervisionCard).mockResolvedValue({
      success: true,
      found: true,
      page_number: null,
      material_id: null,
      error: null,
    })
    const { result } = setup()
    await act(() => result.current.detectSupervisionCard())
    expect(toast.success).toHaveBeenCalledWith('已识别监督卡', { duration: 6000 })
  })

  it('没找到 → 报错，绝不报成功（否则必填项空着而律师以为齐了）', async () => {
    vi.mocked(detectSupervisionCard).mockResolvedValue({
      success: false,
      found: false,
      page_number: null,
      material_id: null,
      error: '合同 PDF 末页没有监督卡',
    })
    const { result } = setup()
    await act(() => result.current.detectSupervisionCard())
    expect(toast.error).toHaveBeenCalledWith('合同 PDF 末页没有监督卡', { duration: 8000 })

    vi.mocked(detectSupervisionCard).mockResolvedValue({
      success: false,
      found: false,
      page_number: null,
      material_id: null,
      error: null,
    })
    await act(() => result.current.detectSupervisionCard())
    expect(toast.error).toHaveBeenCalledWith('没在合同文件里找到办案质量监督卡', { duration: 8000 })
  })
})

describe('提交归档到 OA', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    // 默认：后端建出会话 7，第一次轮询就是终态（各用例按需改成别的序列）
    vi.mocked(applyArchive).mockResolvedValue({ id: 7, status: 'pending' } as never)
    vi.mocked(getArchiveSession).mockResolvedValue({ id: 7, status: 'completed' } as never)
  })

  it('盘上没有最终卷宗时什么都不做（不给 OA 传一个不存在的路径）', async () => {
    vi.mocked(getArchiveProducts).mockResolvedValue(NO_PRODUCTS)
    const { result } = setup()
    await flush()

    expect(result.current.artifacts?.finalPdfPath).toBeNull()
    await act(() => result.current.submitToOA())
    expect(applyArchive).not.toHaveBeenCalled()
    expect(result.current.oa.phase).toBe('idle')
  })

  it('只传 Final PDF 的绝对路径（4-案卷材料与 1-3 号文书已在里面，重复传就是散件）', async () => {
    const { result } = setup()
    await flush()

    let pending!: Promise<void>
    act(() => {
      pending = result.current.submitToOA()
    })
    await flush()
    expect(result.current.oa.phase).toBe('running')

    await advance(OA_TICK_MS)
    await act(async () => {
      await pending
    })

    expect(applyArchive).toHaveBeenCalledWith([FINAL_PATH])
    expect(result.current.oa.phase).toBe('done')
    expect(result.current.oa.status).toBe('completed')
    expect(result.current.oa.ticks).toBe(1)
  })

  it('已经点了（submitting）再点一次不会提交两遍', async () => {
    let release!: (v: OAArchiveSession) => void
    vi.mocked(applyArchive).mockReturnValue(
      new Promise<OAArchiveSession>((r) => {
        release = r
      }),
    )
    const { result } = setup()
    await flush()

    let pending!: Promise<void>
    act(() => {
      pending = result.current.submitToOA()
    })
    expect(result.current.oa.phase).toBe('submitting')
    await act(() => result.current.submitToOA())
    expect(applyArchive).toHaveBeenCalledTimes(1)

    await act(async () => {
      release({ id: 7, status: 'pending' } as never)
    })
    await flush()
    expect(result.current.oa.phase).toBe('running')

    await advance(OA_TICK_MS)
    await act(async () => {
      await pending
    })
    expect(result.current.oa.phase).toBe('done')
    expect(applyArchive).toHaveBeenCalledTimes(1)
  })

  it('轮询中（running）再点一次同样被忽略', async () => {
    const { result } = setup()
    await flush()

    let pending!: Promise<void>
    act(() => {
      pending = result.current.submitToOA()
    })
    await flush()
    expect(result.current.oa.phase).toBe('running')

    await act(() => result.current.submitToOA())
    expect(applyArchive).toHaveBeenCalledTimes(1)

    await advance(OA_TICK_MS)
    await act(async () => {
      await pending
    })
  })

  // 后端没给 id 时不该假装「已提交成功」：status 原样上屏（可能是 failed），也不开始轮询。
  it('后端没给会话 id → 直接 done 并原样落状态，不轮询', async () => {
    vi.mocked(applyArchive).mockResolvedValue({ status: 'failed', error_message: '没有律所案件编号' } as never)
    const { result } = setup()
    await flush()

    await act(() => result.current.submitToOA())
    expect(getArchiveSession).not.toHaveBeenCalled()
    expect(result.current.oa.phase).toBe('done')
    expect(result.current.oa.status).toBe('failed')
    expect(result.current.oa.session?.error_message).toBe('没有律所案件编号')

    // 回包连 status 都没带：界面拿 '' 而不是 undefined（否则后面每条相位判断都落空）
    vi.mocked(applyArchive).mockResolvedValue({} as never)
    await act(() => result.current.submitToOA())
    expect(result.current.oa.phase).toBe('done')
    expect(result.current.oa.status).toBe('')
  })

  it('会话回包里没带 status 时按空串处理，且不当成终态（接着轮询到真终态）', async () => {
    vi.mocked(applyArchive).mockResolvedValue({ id: 7 } as never)
    vi.mocked(getArchiveSession)
      .mockResolvedValueOnce({ id: 7 } as never)
      .mockResolvedValueOnce({ id: 7, status: 'completed' } as never)
    const { result } = setup()
    await flush()

    let pending!: Promise<void>
    act(() => {
      pending = result.current.submitToOA()
    })
    await flush()

    await advance(OA_TICK_MS)
    expect(result.current.oa.status).toBe('')
    expect(result.current.oa.phase).toBe('running')
    expect(getArchiveSession).toHaveBeenCalledWith(7)

    await advance(OA_TICK_MS)
    await act(async () => {
      await pending
    })
    expect(result.current.oa.phase).toBe('done')
    expect(result.current.oa.status).toBe('completed')
    expect(result.current.oa.ticks).toBe(2)
  })

  it('提交本身失败（反查不到合同）→ done + 后端原话', async () => {
    vi.mocked(applyArchive).mockRejectedValue(new Error('无法根据文件路径找到关联合同'))
    const { result } = setup()
    await flush()

    await act(() => result.current.submitToOA())
    expect(result.current.oa.phase).toBe('done')
    expect(result.current.oa.error).toBe('无法根据文件路径找到关联合同')
    expect(getArchiveSession).not.toHaveBeenCalled()
  })

  it('会话 pending/in_progress 时继续轮询，ticks 逐拍上涨，终态才收工', async () => {
    vi.mocked(applyArchive).mockResolvedValue({ id: 7, status: 'pending' } as never)
    vi.mocked(getArchiveSession)
      .mockResolvedValueOnce({ id: 7, status: 'in_progress' } as never)
      .mockResolvedValueOnce({ id: 7, status: 'Running' } as never)
      .mockResolvedValueOnce({ id: 7, status: 'cancelled' } as never)
    const { result } = setup()
    await flush()

    let pending!: Promise<void>
    act(() => {
      pending = result.current.submitToOA()
    })
    await flush()
    expect(result.current.oa.phase).toBe('running')

    await advance(OA_TICK_MS)
    expect(result.current.oa.ticks).toBe(1)
    expect(result.current.oa.status).toBe('in_progress')

    await advance(OA_TICK_MS)
    // 形状不同的大小写也要认（后端常量是小写，但别拿大小写赌终态）
    expect(result.current.oa.status).toBe('Running')
    expect(result.current.oa.phase).toBe('running')

    await advance(OA_TICK_MS)
    await act(async () => {
      await pending
    })
    expect(result.current.oa.phase).toBe('done')
    expect(result.current.oa.status).toBe('cancelled')
    expect(result.current.oa.ticks).toBe(3)
  })

  // 网络抖一下不当场判死；成功一次就把计数归零（否则一次抖动会让后续 9 次都算「连续」）
  it('连续查询失败宽限 10 次；中间成功一次就归零', async () => {
    vi.mocked(applyArchive).mockResolvedValue({ id: 7, status: 'pending' } as never)
    const failing = vi.fn().mockRejectedValue(new Error('网关抖了'))
    vi.mocked(getArchiveSession).mockImplementation(failing)
    const { result } = setup()
    await flush()

    let pending!: Promise<void>
    act(() => {
      pending = result.current.submitToOA()
    })
    await flush()

    await advance(OA_TICK_MS * (OA_MAX_QUERY_ERRORS - 1))
    expect(result.current.oa.phase).toBe('running')
    expect(result.current.oa.error).toBeNull()

    // 抖完这一拍成功：计数归零
    vi.mocked(getArchiveSession).mockResolvedValueOnce({ id: 7, status: 'in_progress' } as never)
    await advance(OA_TICK_MS)
    expect(result.current.oa.phase).toBe('running')

    // 再失败 9 次仍在跑（若不归零，这里早就 done 了）
    await advance(OA_TICK_MS * (OA_MAX_QUERY_ERRORS - 1))
    expect(result.current.oa.phase).toBe('running')
    expect(result.current.oa.error).toBeNull()

    // 第 10 次连续失败 → 收工并上屏原因
    await advance(OA_TICK_MS)
    await act(async () => {
      await pending
    })
    expect(result.current.oa.phase).toBe('done')
    expect(result.current.oa.error).toBe('网关抖了')
  })

  it('450 拍（15 分钟）还没终态 → phase=timeout，不无限轮询', async () => {
    vi.mocked(applyArchive).mockResolvedValue({ id: 7, status: 'pending' } as never)
    vi.mocked(getArchiveSession).mockResolvedValue({ id: 7, status: 'in_progress' } as never)
    const { result } = setup()
    await flush()

    let pending!: Promise<void>
    act(() => {
      pending = result.current.submitToOA()
    })
    await flush()

    await advance(OA_TICK_MS * OA_MAX_POLLS)
    await act(async () => {
      await pending
    })
    expect(result.current.oa.phase).toBe('timeout')
    expect(getArchiveSession).toHaveBeenCalledTimes(OA_MAX_POLLS)
  })

  // 抽屉关掉之后还在后台一晚上拉会话是真实事故（见 alive ref 的注释）
  it('卸载后立刻停：下一拍不再发查询', async () => {
    vi.mocked(applyArchive).mockResolvedValue({ id: 7, status: 'pending' } as never)
    const { result, unmount } = setup()
    await flush()

    let pending!: Promise<void>
    act(() => {
      pending = result.current.submitToOA()
    })
    await flush()
    expect(result.current.oa.phase).toBe('running')

    unmount()
    await advance(OA_TICK_MS * 5)
    expect(getArchiveSession).not.toHaveBeenCalled()
    await act(async () => {
      await pending
    })
  })

  it('卸载时正有一拍在路上：那次回包也不写状态、不再续下一拍', async () => {
    vi.mocked(applyArchive).mockResolvedValue({ id: 7, status: 'pending' } as never)
    let releaseSession!: (v: OAArchiveSession) => void
    vi.mocked(getArchiveSession).mockReturnValue(
      new Promise<OAArchiveSession>((r) => {
        releaseSession = r
      }),
    )
    const { result, unmount } = setup()
    await flush()

    let pending!: Promise<void>
    act(() => {
      pending = result.current.submitToOA()
    })
    await flush()

    // 第一拍已经在路上，此时用户关掉抽屉
    await advance(OA_TICK_MS)
    expect(getArchiveSession).toHaveBeenCalledTimes(1)
    unmount()
    await act(async () => {
      releaseSession({ id: 7, status: 'completed' } as never)
      await pending
    })
    await advance(OA_TICK_MS * 5)
    expect(getArchiveSession).toHaveBeenCalledTimes(1)
  })
})
