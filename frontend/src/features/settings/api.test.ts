/**
 * settings api 单测（node 环境）。
 *
 * 钉住所有状态卡端点与后端 SystemConfig CRUD/运维端点的真实路径与参数形状。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const { get, post, patch, del } = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  patch: vi.fn(),
  del: vi.fn(),
}))

vi.mock('@/lib/api', () => ({ api: { get, post, patch, delete: del } }))

import {
  clearSystemConfigCache,
  createSystemConfig,
  deleteSystemConfig,
  fetchAgentUsage,
  fetchLlmModels,
  fetchQClusterStatus,
  fetchSystemConfigs,
  initDefaultSystemConfigs,
  patchSystemConfig,
  probeBackend,
  testLlmConnection,
} from './api'

const reply = <T,>(value: T) => ({ json: () => Promise.resolve(value) })

beforeEach(() => {
  vi.clearAllMocks()
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('fetchQClusterStatus', () => {
  it('GET task-queue/cluster-status 原样返回（clusters=null 表示探测不到，不转成 0）', async () => {
    const status = {
      clusters: null,
      queue_depth: 3,
      succeeded_today: 12,
      failed_today: 1,
      last_success_at: null,
      last_failed_at: null,
      broker_error: '连接被拒绝',
    }
    get.mockReturnValue(reply(status))
    await expect(fetchQClusterStatus()).resolves.toEqual(status)
    expect(get).toHaveBeenCalledWith('task-queue/cluster-status')
  })
})

describe('fetchLlmModels', () => {
  it('拆开 {models} 信封，只返回数组', async () => {
    const models = [{ id: 'gpt-4.1', name: 'GPT-4.1', backend: 'openai', context_window: 128000 }]
    get.mockReturnValue(reply({ models }))
    await expect(fetchLlmModels()).resolves.toEqual(models)
    expect(get).toHaveBeenCalledWith('llm/models')
  })
})

describe('fetchAgentUsage', () => {
  it('默认查 1 天，days 以字符串传（searchParams 只收 string|number）', async () => {
    const usage = {
      runs: 10,
      ok_runs: 9,
      error_runs: 1,
      cancelled_runs: 0,
      error_rate: 0.1,
      avg_duration_ms: 1200,
    }
    get.mockReturnValue(reply(usage))
    await expect(fetchAgentUsage()).resolves.toEqual(usage)
    expect(get).toHaveBeenCalledWith('agent/usage', { searchParams: { days: '1' } })
  })

  it('自定义天数透传', async () => {
    get.mockReturnValue(reply({}))
    await fetchAgentUsage(7)
    expect(get).toHaveBeenCalledWith('agent/usage', { searchParams: { days: '7' } })
  })
})

describe('testLlmConnection', () => {
  it('POST llm/test-connection?model_id=…，无请求体', async () => {
    post.mockReturnValue(reply({ ok: true, model: 'gpt-4.1', backend: 'openai' }))
    await expect(testLlmConnection('gpt-4.1')).resolves.toEqual({ ok: true, model: 'gpt-4.1', backend: 'openai' })
    expect(post).toHaveBeenCalledWith('llm/test-connection', { searchParams: { model_id: 'gpt-4.1' } })
  })
})

describe('probeBackend', () => {
  it('返回一次鉴权 GET 的往返毫秒数（四舍五入为整数）', async () => {
    let t = 0
    vi.stubGlobal('performance', {
      now: () => {
        t += 12.4
        return t
      },
    })
    get.mockReturnValue(reply({ id: 1 }))

    await expect(probeBackend()).resolves.toBe(12)
    expect(get).toHaveBeenCalledWith('organization/me')
  })

  it('请求失败即视为不可达：错误向上抛，不吞成「0ms」', async () => {
    vi.stubGlobal('performance', { now: () => 0 })
    get.mockReturnValue({ json: () => Promise.reject(new Error('网络错误')) })
    await expect(probeBackend()).rejects.toThrow('网络错误')
  })
})

describe('system-configs API', () => {
  it('GET config/system-configs?include_inactive=true 拉取全量分组与分类元数据', async () => {
    const resp = { groups: [], categories: [{ value: 'general', label: '通用配置' }] }
    get.mockReturnValue(reply(resp))
    await expect(fetchSystemConfigs()).resolves.toEqual(resp)
    expect(get).toHaveBeenCalledWith('config/system-configs', { searchParams: { include_inactive: 'true' } })
  })

  it('PATCH config/system-configs/{key} 局部更新', async () => {
    patch.mockReturnValue(reply({ key: 'OCR_PROVIDER', value: 'paddleocr_api' }))
    await patchSystemConfig('OCR_PROVIDER', { value: 'paddleocr_api' })
    expect(patch).toHaveBeenCalledWith('config/system-configs/OCR_PROVIDER', {
      json: { value: 'paddleocr_api' },
    })
  })

  it('POST config/system-configs 创建配置项', async () => {
    const payload = { key: 'CUSTOM_KEY', value: '1', category: 'general', description: '说明', is_secret: false }
    post.mockReturnValue(reply(payload))
    await createSystemConfig(payload)
    expect(post).toHaveBeenCalledWith('config/system-configs', { json: payload })
  })

  it('DELETE config/system-configs/{key} 删除配置项', async () => {
    del.mockReturnValue(reply({ success: true }))
    await expect(deleteSystemConfig('CUSTOM_KEY')).resolves.toEqual({ success: true })
    expect(del).toHaveBeenCalledWith('config/system-configs/CUSTOM_KEY')
  })

  it('POST init-defaults 与 clear-cache 走独立运维路由', async () => {
    post.mockReturnValue(reply({ success: true, created_count: 2, created_keys: ['A', 'B'] }))
    await expect(initDefaultSystemConfigs()).resolves.toEqual({
      success: true,
      created_count: 2,
      created_keys: ['A', 'B'],
    })
    expect(post).toHaveBeenCalledWith('config/system-configs/init-defaults')

    post.mockReturnValue(reply({ success: true, cleared_count: 52 }))
    await expect(clearSystemConfigCache()).resolves.toEqual({ success: true, cleared_count: 52 })
    expect(post).toHaveBeenCalledWith('config/system-configs/clear-cache')
  })
})
