// @vitest-environment jsdom
/**
 * 演示后端封装的四态契约（`demo-api.ts`）：成功 / 失败 / 空返回 / 超时。
 *
 * 为什么这些断言值得存在——它们钉的全是「现场不能卡死、也不能骗人」：
 *
 * 1. **成功**：原样把后端结果交出去（`/context` 的真 id、`/run` 的结果与耗时）；
 * 2. **失败**：`/context`、`/reset`、`/archive-pdf` 一律吞掉异常返回 `null`，
 *    由调用方用 `DEMO_CONTEXT_MISSING_MESSAGE` 报警。**绝不回退占位 ID（1,1,1）**：
 *    曾经这里 catch 后回 `DEFAULT_DEMO_CONTEXT`，演示库没 seed、token 也失效时界面
 *    看起来完全正常，主持人到台上打开的却是一个空包；
 * 3. **空返回**：后端自己没找到主案时仍会回 200 + `contract_id: 1 / pack_message_id: 1`，
 *    那不是真 ID —— `isDemoContextReady()` 必须把它判成「没就绪」；
 * 4. **超时**：`/run` 超过 3 秒自动切预置终态截图（`timedOut: true`），
 *    而且**每个动作各用自己那张图**：`generate_contract` 曾经借 `oa-filing.png`，
 *    超时那一刻屏幕上明文写着「BOT 已立案」，与主持人刚说的「正在生成合同」对不上。
 *
 * 网络层只 mock `@/lib/api` 的 `createApiClient`（JWT 刷新 / 401 跳转属于 `lib/api`
 * 自己的测试范围）；这里要锁的是本文件自己的逻辑，不碰真实网络。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const net = vi.hoisted(() => {
  const json = vi.fn((path: string): Promise<unknown> => Promise.resolve({ path }))
  const blob = vi.fn((path: string): Promise<Blob> => Promise.resolve(new Blob([path])))
  const reply = (path: string) => ({ json: () => json(path), blob: () => blob(path) })
  return {
    json,
    blob,
    get: vi.fn((path: string) => reply(path)),
    post: vi.fn((path: string) => reply(path)),
  }
})

vi.mock('@/lib/api', () => ({
  createApiClient: () => ({ get: net.get, post: net.post }),
}))

import {
  DEFAULT_DEMO_CONTEXT,
  DEMO_CONTEXT_MISSING_MESSAGE,
  FALLBACK_SCREENSHOT_MAP,
  fetchDemoContext,
  fetchFinalArchivePdfUrl,
  isDemoContextReady,
  resetDemoShowState,
  runDemoActionWithFallback,
  type DemoContext,
  type DemoRunResult,
} from './demo-api'

const createObjectURL = vi.fn(() => 'blob:demo-archive-pdf')

/** 库里真的有主案时的上下文（id 都不是 1） */
const READY_CONTEXT: DemoContext = {
  ...DEFAULT_DEMO_CONTEXT,
  contract_id: 42,
  case_id: 43,
  pack_message_id: 77,
  oa_case_number: '(2026)京01民初1234号',  // privacy-allow：测试夹具（虚构数据，非真实当事人/案号/电话）
}

beforeEach(() => {
  net.json.mockReset()
  net.blob.mockReset()
  net.get.mockClear()
  net.post.mockClear()
  createObjectURL.mockClear()
  // jsdom 不实现 URL.createObjectURL：这里装一个能记账的替身，测完删掉
  Object.defineProperty(URL, 'createObjectURL', { value: createObjectURL, writable: true, configurable: true })
})

afterEach(() => {
  Reflect.deleteProperty(URL, 'createObjectURL')
  vi.useRealTimers()
})

describe('fetchDemoContext：成功 / 失败 / 空返回三态', () => {
  it('成功：原样返回 /context（演示库主案的真 id 一个都不改）', async () => {
    net.json.mockResolvedValue(READY_CONTEXT)
    await expect(fetchDemoContext()).resolves.toEqual(READY_CONTEXT)
    expect(net.get).toHaveBeenCalledWith('demo/litigation/context')
  })

  it('失败：返回 null，不回退占位 ID（否则空包要到台上才被发现）', async () => {
    net.json.mockRejectedValue(new Error('502 Bad Gateway'))
    await expect(fetchDemoContext()).resolves.toBeNull()
  })

  it('空返回：后端回 null 也当「没取到」（调用方据此报修复动作）', async () => {
    net.json.mockResolvedValue(null)
    await expect(fetchDemoContext()).resolves.toBeNull()
    // 四个入口共用这一句措辞：现场读到的必须是修复动作，不是各页自编一句
    expect(DEMO_CONTEXT_MISSING_MESSAGE).toContain('make match-demo-seed')
  })
})

describe('isDemoContextReady：拦掉两种「不可用」', () => {
  it('null 不算就绪', () => {
    expect(isDemoContextReady(null)).toBe(false)
  })

  it('后端 200 但回占位 ID（contract=1 且 pack=1）也不算就绪', () => {
    expect(isDemoContextReady(DEFAULT_DEMO_CONTEXT)).toBe(false)
    expect(isDemoContextReady({ ...DEFAULT_DEMO_CONTEXT, contract_id: 1, pack_message_id: 1 })).toBe(false)
  })

  it('两处只要有一处是真 ID 就算就绪（判据是「两个都是 1」而不是「任一为 1」）', () => {
    expect(isDemoContextReady({ ...DEFAULT_DEMO_CONTEXT, contract_id: 9 })).toBe(true)
    expect(isDemoContextReady({ ...DEFAULT_DEMO_CONTEXT, pack_message_id: 9 })).toBe(true)
    expect(isDemoContextReady(READY_CONTEXT)).toBe(true)
  })
})

describe('resetDemoShowState：起跑线复位', () => {
  it('成功：POST demo/litigation/reset，原样返回复位回执', async () => {
    const receipt = {
      db_name: 'fachuan_demo',
      pack_message_id: 77,
      reset_draft: true,
      purged_uploads: 2,
      purged_files: 9,
      purged_sms: 3,
      purged_sms_files: 3,
      purged_case_logs: 3,
      baseline_sms_repaired: ['case_number'],
    }
    net.json.mockResolvedValue(receipt)
    await expect(resetDemoShowState()).resolves.toEqual(receipt)
    expect(net.post).toHaveBeenCalledWith('demo/litigation/reset')
  })

  it('失败：吞掉异常返回 null（复位失败最多画面变脏，不能卡住「进入演示」/ ↺）', async () => {
    net.json.mockRejectedValue(new Error('ECONNREFUSED'))
    await expect(resetDemoShowState()).resolves.toBeNull()
  })
})

describe('runDemoActionWithFallback：永不白屏', () => {
  it('成功：直接用后端结果，不走兜底图', async () => {
    const result: DemoRunResult = {
      success: true,
      action: 'oa_filing',
      elapsed_ms: 880,
      summary: 'BOT 已立案',
      case_number: '(2026)京01民初1234号',  // privacy-allow：测试夹具（虚构数据，非真实当事人/案号/电话）
    }
    net.json.mockResolvedValue(result)
    await expect(runDemoActionWithFallback('oa_filing')).resolves.toEqual(result)
    expect(net.post).toHaveBeenCalledWith('demo/litigation/run/oa_filing')
    expect(result.timedOut).toBeUndefined()
  })

  it('接口抛错：切预置终态截图，摘要说明「暂不可达」（不能让主持人对着白屏）', async () => {
    net.json.mockRejectedValue(new Error('Network Error'))
    const res = await runDemoActionWithFallback('court_sms_bridge')
    expect(res).toMatchObject({
      success: true,
      action: 'court_sms_bridge',
      timedOut: true,
      fallbackImage: FALLBACK_SCREENSHOT_MAP.court_sms_bridge,
    })
    expect(res.summary).toContain('演示接口暂不可达')
    expect(typeof res.elapsed_ms).toBe('number')
  })

  it('3 秒没回：自动切兜底（现场按 ▶ 之后永远不会停在等待态）', async () => {
    vi.useFakeTimers()
    net.json.mockReturnValue(new Promise<never>(() => {}))
    const pending = runDemoActionWithFallback('multi_agent_score')
    await vi.advanceTimersByTimeAsync(3_000)
    const res = await pending
    expect(res).toMatchObject({
      action: 'multi_agent_score',
      timedOut: true,
      elapsed_ms: 3_000,
      fallbackImage: FALLBACK_SCREENSHOT_MAP.multi_agent_score,
    })
    expect(res.summary).toContain('响应超过 3 秒')
  })

  it('超时时长可按调用方要求放宽（重活不按 3 秒算）', async () => {
    vi.useFakeTimers()
    net.json.mockReturnValue(new Promise<never>(() => {}))
    const pending = runDemoActionWithFallback('oa_archive_submit', 8_000)
    await vi.advanceTimersByTimeAsync(7_999)
    expect(net.json).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1)
    await expect(pending).resolves.toMatchObject({ timedOut: true, elapsed_ms: 8_000 })
  })
})

describe('FALLBACK_SCREENSHOT_MAP：每个动作各用自己那张图', () => {
  it('八个动作一个不缺（新加动作必须同时补图，否则超时那刻是空白）', () => {
    expect(Object.keys(FALLBACK_SCREENSHOT_MAP).sort()).toEqual([
      'court_filing_submit',
      'court_inbox_sync',
      'court_sms_bridge',
      'demo_restore_blocks',
      'generate_contract',
      'multi_agent_score',
      'oa_archive_submit',
      'oa_filing',
    ])
  })

  it('generate_contract 不再借 oa-filing（借了就会在「正在生成合同」时说「BOT 已立案」）', () => {
    expect(FALLBACK_SCREENSHOT_MAP.generate_contract).not.toBe(FALLBACK_SCREENSHOT_MAP.oa_filing)
    expect(FALLBACK_SCREENSHOT_MAP.demo_restore_blocks).not.toBe(FALLBACK_SCREENSHOT_MAP.oa_archive_submit)
  })

  it('全部落在 /demo-litigation/fallbacks/ 下（图由 e2e/demo-capture-fallbacks.mjs 真跑真截）', () => {
    for (const [action, url] of Object.entries(FALLBACK_SCREENSHOT_MAP)) {
      expect(url, `${action} 的兜底图路径不对`).toMatch(/^\/demo-litigation\/fallbacks\/[a-z-]+\.png$/)
    }
  })
})

describe('fetchFinalArchivePdfUrl', () => {
  it('成功：把 blob 转成前端能预览的 objectURL', async () => {
    const pdf = new Blob(['%PDF-1.7'], { type: 'application/pdf' })
    net.blob.mockResolvedValue(pdf)
    await expect(fetchFinalArchivePdfUrl()).resolves.toBe('blob:demo-archive-pdf')
    expect(net.get).toHaveBeenCalledWith('demo/litigation/archive-pdf')
    expect(createObjectURL).toHaveBeenCalledWith(pdf)
  })

  it('失败：返回 null（页面继续用占位状态，不弹错误）', async () => {
    net.blob.mockRejectedValue(new Error('404 Not Found'))
    await expect(fetchFinalArchivePdfUrl()).resolves.toBeNull()
    expect(createObjectURL).not.toHaveBeenCalled()
  })
})
