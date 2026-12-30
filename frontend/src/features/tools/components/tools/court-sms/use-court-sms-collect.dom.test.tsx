// @vitest-environment jsdom
/**
 * useCourtSmsCollect 单测（jsdom + fake timers）。
 *
 * 这是「短信 + 手机号后四位」那条链路的编排层，四条主路必须钉死：
 * 1. 进卡片先探「这台机器怎么取文书」，探失败也不能挡收短信；
 * 2. 排队成功后按 1.5s 轮询，`verifying`（核验后四位）要能传到界面上；
 * 3. `done` + 收到送达 → 回调 sms_id（卡片据此打开处理弹窗），没收到就只提示；
 * 4. `failed`（后四位不对 / 链接不完整）→ 落到 failed 态并带可读原因。
 */
import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../../../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../../api')>()
  return {
    ...actual,
    getCourtSmsCollectCapability: vi.fn(),
    startCourtSmsCollect: vi.fn(),
    getCourtSmsCollectStatus: vi.fn(),
  }
})

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }))

import { toast } from 'sonner'

import {
  getCourtSmsCollectCapability,
  getCourtSmsCollectStatus,
  startCourtSmsCollect,
  type CourtSmsCollectStatus,
} from '../../../api'

import { useCourtSmsCollect, type UseSmsCollectResult } from './use-court-sms-collect'

const capMock = vi.mocked(getCourtSmsCollectCapability)
const startMock = vi.mocked(startCourtSmsCollect)
const statusMock = vi.mocked(getCourtSmsCollectStatus)

/** 轮询一拍 = 1500ms（与 hook 的 POLL_MS 对齐） */
const TICK = 1500

const SMS = '【某某区人民法院】张三你好，请查收（2026）粤0000民初1号案件中你的送达文书。点击链接查阅：https://zxfw.court.gov.cn/zxfw/#/pagesAjkj/app/wssd/index?qdbh=a&sdbh=b&sdsin=c' // privacy-allow：测试夹具（虚构案号）

function makeStatus(patch: Partial<CourtSmsCollectStatus>): CourtSmsCollectStatus {
  return {
    status: 'downloading',
    mode: 'api',
    message: '',
    imported: [],
    skipped: [],
    failed: [],
    updated_at: '',
    ...patch,
  }
}

async function flush() {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(0)
  })
}

async function tick(ms = TICK) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
}

/** 起一次代收：start 会一直挂着到轮询结束，所以先拿到 pending，再逐拍推进 */
async function begin(result: { current: UseSmsCollectResult }, content = SMS, digits = '0615') {
  let pending!: Promise<void>
  await act(async () => {
    pending = result.current.start(content, digits)
  })
  return () =>
    act(async () => {
      await pending
    })
}

function setup(onImported = vi.fn()) {
  const utils = renderHook(() => useCourtSmsCollect({ onImported }))
  return { ...utils, onImported }
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.useFakeTimers()
  capMock.mockResolvedValue({ mode: 'api', plugins: true, uses_browser: false })
})

afterEach(() => {
  vi.useRealTimers()
})

describe('useCourtSmsCollect', () => {
  it('进卡片探一次能力：拿到后写进 state', async () => {
    capMock.mockResolvedValue({ mode: 'browser', plugins: false, uses_browser: true })
    const { result } = setup()

    await flush()

    expect(capMock).toHaveBeenCalledTimes(1)
    expect(result.current.capability?.mode).toBe('browser')
    expect(result.current.phase).toBe('idle')
  })

  it('能力探测失败不影响收短信：capability 保持 null', async () => {
    capMock.mockRejectedValue(new Error('boom'))
    const { result } = setup()

    await flush()

    expect(result.current.capability).toBeNull()
    expect(result.current.phase).toBe('idle')
  })

  it('把短信原文与后四位一起交给后端排队', async () => {
    startMock.mockResolvedValue({ jobId: 'job-1', mode: 'api' })
    statusMock.mockResolvedValue(makeStatus({ status: 'done', message: '文书已收好' }))
    const { result } = setup()
    await flush()

    const settle = await begin(result)
    await tick()
    await settle()

    expect(startMock).toHaveBeenCalledWith(SMS, '0615')
  })

  it('done 且收到送达：回调 sms_id，并提示成功', async () => {
    startMock.mockResolvedValue({ jobId: 'job-1', mode: 'api' })
    statusMock.mockResolvedValue(
      makeStatus({
        status: 'done',
        message: '文书已收好，正在匹配案件',
        imported: [{ sms_id: 77, case_number: '（2026）粤0000民初1号', court: '某某法院', subject: '传票.pdf' }], // privacy-allow：测试夹具
      }),
    )
    const { result, onImported } = setup()
    await flush()

    const settle = await begin(result)
    await tick()
    await settle()

    expect(result.current.phase).toBe('done')
    expect(result.current.imported).toHaveLength(1)
    expect(onImported).toHaveBeenCalledWith(77)
    expect(toast.success).toHaveBeenCalled()
  })

  it('done 但没收到文书：只提示，不打开处理弹窗', async () => {
    startMock.mockResolvedValue({ jobId: 'job-2', mode: 'api' })
    statusMock.mockResolvedValue(makeStatus({ status: 'done', message: '这条送达没有可取的文书' }))
    const { result, onImported } = setup()
    await flush()

    const settle = await begin(result)
    await tick()
    await settle()

    expect(result.current.phase).toBe('done')
    expect(onImported).not.toHaveBeenCalled()
    expect(toast.info).toHaveBeenCalledWith('这条送达没有可取的文书')
  })

  it('verifying → downloading 两个阶段原样透出（界面据此说「正在核验后四位」）', async () => {
    startMock.mockResolvedValue({ jobId: 'job-3', mode: 'browser' })
    statusMock.mockResolvedValueOnce(makeStatus({ status: 'verifying' }))
    statusMock.mockResolvedValueOnce(makeStatus({ status: 'downloading' }))
    statusMock.mockResolvedValueOnce(makeStatus({ status: 'done', message: '没有可取的文书' }))
    const { result } = setup()
    await flush()

    const settle = await begin(result)
    await tick()
    expect(result.current.phase).toBe('running')
    expect(result.current.status).toBe('verifying')

    await tick()
    expect(result.current.status).toBe('downloading')
    await tick()
    await settle()
  })

  it('排队超过 45 秒仍未开始：提示后台队列没跑（别让人干等 6 分钟）', async () => {
    startMock.mockResolvedValue({ jobId: 'job-q', mode: 'api' })
    statusMock.mockResolvedValue(makeStatus({ status: 'queued' }))
    const { result } = setup()
    await flush()

    const settle = await begin(result)
    for (let i = 0; i < 31; i++) await tick()

    expect(result.current.status).toBe('queued')
    expect(result.current.message).toMatch(/qcluster/)

    statusMock.mockResolvedValue(makeStatus({ status: 'done', message: '这条送达没有可取的文书' }))
    await tick()
    await settle()
  })

  it('后端 failed：落到 failed 态并把原因带给界面（后四位不对）', async () => {
    startMock.mockResolvedValue({ jobId: 'job-4', mode: 'api' })
    statusMock.mockResolvedValue(makeStatus({ status: 'failed', message: '手机号后四位不对，法院核验没通过' }))
    const { result } = setup()
    await flush()

    const settle = await begin(result)
    await tick()
    await settle()

    expect(result.current.phase).toBe('failed')
    expect(result.current.message).toBe('手机号后四位不对，法院核验没通过')
    expect(toast.error).toHaveBeenCalledWith('手机号后四位不对，法院核验没通过')
  })

  it('排队就失败（接口报错）：不进入轮询', async () => {
    startMock.mockRejectedValue(new Error('收短信任务没排上'))
    const { result } = setup()
    await flush()

    await act(async () => {
      await result.current.start(SMS, '0615')
    })

    expect(result.current.phase).toBe('failed')
    expect(result.current.message).toBe('收短信任务没排上')
    expect(statusMock).not.toHaveBeenCalled()
  })

  it('reset：回到 idle，能力探测结果保留', async () => {
    startMock.mockResolvedValue({ jobId: 'job-5', mode: 'api' })
    statusMock.mockResolvedValue(makeStatus({ status: 'failed', message: 'x' }))
    const { result } = setup()
    await flush()
    const settle = await begin(result)
    await tick()
    await settle()

    act(() => {
      result.current.reset()
    })

    expect(result.current.phase).toBe('idle')
    expect(result.current.message).toBe('')
    expect(result.current.capability?.mode).toBe('api')
  })
})
