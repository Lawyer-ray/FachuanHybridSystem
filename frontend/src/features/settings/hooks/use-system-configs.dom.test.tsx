// @vitest-environment jsdom
/**
 * use-system-configs hooks 单测（jsdom）：覆盖全部 mutation 的成功/失败 toast 分支。
 */
import type { ReactNode } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const stubs = vi.hoisted(() => ({
  fetchSystemConfigs: vi.fn(),
  patchSystemConfig: vi.fn(),
  createSystemConfig: vi.fn(),
  deleteSystemConfig: vi.fn(),
  initDefaultSystemConfigs: vi.fn(),
  clearSystemConfigCache: vi.fn(),
  toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() },
}))

vi.mock('../api', () => ({
  fetchSystemConfigs: stubs.fetchSystemConfigs,
  patchSystemConfig: stubs.patchSystemConfig,
  createSystemConfig: stubs.createSystemConfig,
  deleteSystemConfig: stubs.deleteSystemConfig,
  initDefaultSystemConfigs: stubs.initDefaultSystemConfigs,
  clearSystemConfigCache: stubs.clearSystemConfigCache,
}))
vi.mock('sonner', () => ({ toast: stubs.toast }))

import { settingsKeys } from '../constants'
import type { SystemConfigItem, SystemConfigListResponse } from '../types'
import {
  useClearSystemConfigCache,
  useCreateSystemConfig,
  useDeleteSystemConfig,
  useInitDefaultSystemConfigs,
  usePatchSystemConfig,
} from './use-system-configs'

function makeItem(overrides: Partial<SystemConfigItem> = {}): SystemConfigItem {
  return {
    key: 'K1',
    value: 'old',
    category: 'general',
    description: 'desc',
    is_secret: false,
    is_active: true,
    has_value: true,
    value_kind: 'text',
    options: [],
    boolean_values: [],
    is_multi_key: false,
    description_locked: false,
    masked_display: '',
    masked_segments: [],
    value_summary: '',
    segment_count: 0,
    decrypt_failed: false,
    decrypt_error: '',
    updated_at: '2026-12-28T08:00:00Z',
    ...overrides,
  }
}

function makeWrapper() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('use-system-configs mutations', () => {
  it('patch / create / delete 成功与失败各自提示 toast', async () => {
    const wrapper = makeWrapper()

    stubs.patchSystemConfig.mockResolvedValueOnce({ key: 'K1' }).mockRejectedValueOnce(new Error('patch fail'))
    const patchHook = renderHook(() => usePatchSystemConfig(), { wrapper })
    await act(async () => {
      await patchHook.result.current.mutateAsync({ key: 'K1', payload: { value: 'v' } })
    })
    expect(stubs.toast.success).toHaveBeenCalledWith('已保存 K1')
    await act(async () => {
      await patchHook.result.current.mutateAsync({ key: 'K1', payload: { value: 'v' } }).catch(() => undefined)
    })
    expect(stubs.toast.error).toHaveBeenCalledWith('patch fail')

    stubs.createSystemConfig.mockResolvedValueOnce({ key: 'K2' }).mockRejectedValueOnce(new Error('dup'))
    const createHook = renderHook(() => useCreateSystemConfig(), { wrapper })
    await act(async () => {
      await createHook.result.current.mutateAsync({
        key: 'K2',
        value: '',
        category: 'general',
        description: '',
        is_secret: false,
      })
    })
    expect(stubs.toast.success).toHaveBeenCalledWith('已创建配置项 K2')
    await act(async () => {
      await createHook.result.current
        .mutateAsync({ key: 'K2', value: '', category: 'general', description: '', is_secret: false })
        .catch(() => undefined)
    })
    expect(stubs.toast.error).toHaveBeenCalledWith('dup')

    stubs.deleteSystemConfig.mockResolvedValueOnce({ success: true }).mockRejectedValueOnce(new Error('del fail'))
    const delHook = renderHook(() => useDeleteSystemConfig(), { wrapper })
    await act(async () => {
      await delHook.result.current.mutateAsync('K2')
    })
    expect(stubs.toast.success).toHaveBeenCalledWith('已删除配置项 K2')
    await act(async () => {
      await delHook.result.current.mutateAsync('K2').catch(() => undefined)
    })
    expect(stubs.toast.error).toHaveBeenCalledWith('del fail')
  })

  it('init-defaults（新增 >0 / 已全存在 / 失败）与 clear-cache（成功 / 失败）', async () => {
    const wrapper = makeWrapper()

    stubs.initDefaultSystemConfigs
      .mockResolvedValueOnce({ success: true, created_count: 3, created_keys: ['A', 'B', 'C'] })
      .mockResolvedValueOnce({ success: true, created_count: 0, created_keys: [] })
      .mockRejectedValueOnce(new Error('init err'))
    const initHook = renderHook(() => useInitDefaultSystemConfigs(), { wrapper })
    await act(async () => {
      await initHook.result.current.mutateAsync()
    })
    expect(stubs.toast.success).toHaveBeenCalledWith('已初始化 3 个缺失的默认配置项')
    await act(async () => {
      await initHook.result.current.mutateAsync()
    })
    expect(stubs.toast.info).toHaveBeenCalledWith('所有默认配置项均已存在')
    await act(async () => {
      await initHook.result.current.mutateAsync().catch(() => undefined)
    })
    expect(stubs.toast.error).toHaveBeenCalledWith('init err')

    stubs.clearSystemConfigCache
      .mockResolvedValueOnce({ success: true, cleared_count: 52 })
      .mockRejectedValueOnce(new Error('cache err'))
    const cacheHook = renderHook(() => useClearSystemConfigCache(), { wrapper })
    await act(async () => {
      await cacheHook.result.current.mutateAsync()
    })
    expect(stubs.toast.success).toHaveBeenCalledWith('已清除配置缓存（共 52 项）')
    await act(async () => {
      await cacheHook.result.current.mutateAsync().catch(() => undefined)
    })
    expect(stubs.toast.error).toHaveBeenCalledWith('cache err')
  })

  it('同分类 patch 直接原地回写缓存且不触发全表 invalidate；跨分类则回退 invalidate', async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
    const initial: SystemConfigListResponse = {
      groups: [{ category: 'general', label: '通用配置', items: [makeItem({ key: 'K1', value: 'old' })] }],
      categories: [
        { value: 'general', label: '通用配置' },
        { value: 'email', label: '邮件配置' },
      ],
    }
    qc.setQueryData(settingsKeys.systemConfigs, initial)
    const invalidateSpy = vi.spyOn(qc, 'invalidateQueries')
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={qc}>{children}</QueryClientProvider>
    )

    // 1. 同分类修改：原地更新缓存，不触发 invalidateQueries
    const updatedSameCat = makeItem({ key: 'K1', value: 'new', updated_at: '2026-12-28T09:00:00Z' })
    stubs.patchSystemConfig.mockResolvedValueOnce(updatedSameCat)
    const patchHook = renderHook(() => usePatchSystemConfig(), { wrapper })
    await act(async () => {
      await patchHook.result.current.mutateAsync({ key: 'K1', payload: { value: 'new' } })
    })
    const cached = qc.getQueryData<SystemConfigListResponse>(settingsKeys.systemConfigs)
    expect(cached?.groups[0]?.items[0]?.value).toBe('new')
    expect(invalidateSpy).not.toHaveBeenCalled()

    // 2. 跨分类修改：回退 invalidateQueries 由后端重排分组
    const movedCat = makeItem({ key: 'K1', category: 'email', value: 'new' })
    stubs.patchSystemConfig.mockResolvedValueOnce(movedCat)
    await act(async () => {
      await patchHook.result.current.mutateAsync({ key: 'K1', payload: { category: 'email' } })
    })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: settingsKeys.systemConfigs })
  })
})
