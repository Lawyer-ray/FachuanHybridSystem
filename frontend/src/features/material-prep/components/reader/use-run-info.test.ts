// @vitest-environment jsdom
/**
 * 顶栏「识别记录」的数据层（`use-run-info.ts`）。
 *
 * 这一行是**附加信息**，所以三件事必须钉住：
 * - 任务详情只收本行要用的字段，进度 / 下载那些不进这个投影；
 * - 请求失败返回 null 而不是抛——查不到最多少一行，不能让阅读器报错；
 * - 没有任务号时一个请求都不发（人工拆分 / 旧草稿不该有假入口）。
 */
import { renderHook, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({ getPdfSplitJob: vi.fn() }))
vi.mock('../../api', () => apiMock)

import { fetchRunInfo, readRunInfo, runEnginesLabel, runLine, useRunInfo } from './use-run-info'

type Payload = Parameters<typeof readRunInfo>[0]

/** 一份后端 PdfSplitJobOut 的测试桩（只列本行用得到的字段，其余由断言外的东西决定） */
function payload(over: Record<string, unknown> = {}): Payload {
  return {
    job_id: 'job-1',
    status: 'review_required',
    layout_mode: 'layout',
    cloud_backend: 'mineru',
    dual_engines: 'mineru,paddleocr_vl',
    total_pages: 164,
    started_at: '2024-09-17T12:00:00Z',
    finished_at: '2024-09-17T12:12:00Z',
    error_message: '',
    ...over,
  } as unknown as Payload
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('readRunInfo：任务详情 → 本行要用的字段', () => {
  it('收窄成固定形状：时间 / 引擎 / 页数 / 错误信息都在', () => {
    expect(readRunInfo(payload())).toEqual({
      status: 'review_required',
      totalPages: 164,
      layoutMode: 'layout',
      cloudBackend: 'mineru',
      dualEngines: 'mineru,paddleocr_vl',
      startedAt: '2024-09-17T12:00:00Z',
      finishedAt: '2024-09-17T12:12:00Z',
      errorMessage: undefined,
    })
  })

  it('后端失败时 error_message 是空串（schema 默认）：收成 undefined，不算「有错误信息」', () => {
    const info = readRunInfo(payload({ error_message: '', started_at: null, finished_at: null }))
    expect(info.errorMessage).toBeUndefined()
    expect(info.startedAt).toBeUndefined()
    expect(info.finishedAt).toBeUndefined()
  })

  it('后端的枚举字段缺失时按默认值收（fast_text / auto / 无交叉比对）', () => {
    const info = readRunInfo(payload({ layout_mode: '', cloud_backend: '', dual_engines: '' }))
    expect(info.layoutMode).toBe('fast_text')
    expect(info.cloudBackend).toBe('auto')
    expect(info.dualEngines).toBe('')
  })
})

describe('fetchRunInfo：失败静默', () => {
  it('请求失败返回 null 而不是抛错（附加信息不该让阅读器进错误态）', async () => {
    apiMock.getPdfSplitJob.mockRejectedValue(new Error('503 Service Unavailable'))
    await expect(fetchRunInfo('job-1')).resolves.toBeNull()
  })

  it('请求成功时返回收窄后的信息', async () => {
    apiMock.getPdfSplitJob.mockResolvedValue(payload())
    await expect(fetchRunInfo('job-1')).resolves.toMatchObject({ status: 'review_required', totalPages: 164 })
    expect(apiMock.getPdfSplitJob).toHaveBeenCalledWith('job-1')
  })
})

describe('useRunInfo：没有任务号就不发请求', () => {
  it('jobId 为空时直接返回 null，且不请求', () => {
    const { result } = renderHook(() => useRunInfo(undefined))
    expect(result.current).toBeNull()
    expect(apiMock.getPdfSplitJob).not.toHaveBeenCalled()
  })

  it('有 jobId 时拉一次并返回收窄后的信息', async () => {
    apiMock.getPdfSplitJob.mockResolvedValue(payload())
    const { result } = renderHook(() => useRunInfo('job-1'))
    await waitFor(() => expect(result.current?.status).toBe('review_required'))
    expect(apiMock.getPdfSplitJob).toHaveBeenCalledTimes(1)
  })

  it('请求失败时保持 null（顶栏那一行整块不渲染）', async () => {
    apiMock.getPdfSplitJob.mockRejectedValue(new Error('boom'))
    const { result } = renderHook(() => useRunInfo('job-1'))
    await waitFor(() => expect(apiMock.getPdfSplitJob).toHaveBeenCalled())
    expect(result.current).toBeNull()
  })
})

describe('runLine：顶栏那行小字的文案', () => {
  it('正常任务：<时间> · <引擎> · <状态>', () => {
    expect(runLine(readRunInfo(payload()))).toBe('9 月 17 日 · MinerU + PaddleOCR-VL · 待复核')
  })

  it('没锁平台时说「自动容灾」，不把内部枚举吐给律师', () => {
    const info = readRunInfo(payload({ cloud_backend: 'auto', dual_engines: '' }))
    expect(runEnginesLabel(info)).toBe('自动容灾')
    expect(runLine(info)).toContain('自动容灾')
  })

  it('单引擎锁定时用平台名', () => {
    const info = readRunInfo(payload({ cloud_backend: 'deepseek', dual_engines: '' }))
    expect(runEnginesLabel(info)).toBe('DeepSeek')
  })

  it('失败任务补失败原因前 40 字（顶栏只有一行）', () => {
    const reason = '识'.repeat(50)
    const line = runLine(readRunInfo(payload({ status: 'failed', error_message: reason })))
    expect(line).toContain(`失败：${'识'.repeat(40)}…`)
    expect(line).not.toContain('识'.repeat(41))
  })

  it('没有开始时间就退回结束时间；两者都没有就说「时间未知」', () => {
    expect(runLine(readRunInfo(payload({ started_at: null })))).toBe(
      '9 月 17 日 · MinerU + PaddleOCR-VL · 待复核',
    )
    const unknown = runLine(readRunInfo(payload({ started_at: null, finished_at: null })))
    expect(unknown.startsWith('时间未知 · ')).toBe(true)
  })
})
