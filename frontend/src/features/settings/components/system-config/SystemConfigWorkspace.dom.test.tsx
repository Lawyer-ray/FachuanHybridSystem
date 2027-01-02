// @vitest-environment jsdom
/**
 * SystemConfigWorkspace 交互集成单测（jsdom）。
 */
import { useState } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const stubs = vi.hoisted(() => ({
  patchSystemConfig: vi.fn(),
  createSystemConfig: vi.fn(),
  deleteSystemConfig: vi.fn(),
  initDefaultSystemConfigs: vi.fn(),
  clearSystemConfigCache: vi.fn(),
  toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() },
}))

vi.mock('../../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../api')>()
  return {
    ...actual,
    patchSystemConfig: stubs.patchSystemConfig,
    createSystemConfig: stubs.createSystemConfig,
    deleteSystemConfig: stubs.deleteSystemConfig,
    initDefaultSystemConfigs: stubs.initDefaultSystemConfigs,
    clearSystemConfigCache: stubs.clearSystemConfigCache,
  }
})
vi.mock('sonner', () => ({ toast: stubs.toast }))

import type { SystemConfigGroup } from '../../types'
import { SystemConfigWorkspace } from './SystemConfigWorkspace'

const MOCK_GROUPS: SystemConfigGroup[] = [
  {
    category: 'ocr',
    label: 'OCR 服务配置',
    items: [
      {
        key: 'OCR_JUDGE_ENABLED',
        value: '0',
        category: 'ocr',
        description: '多引擎分歧自动裁定总闸',
        is_secret: false,
        is_active: true,
        has_value: true,
        value_kind: 'boolean',
        options: [],
        boolean_values: ['1', '0'],
        is_multi_key: false,
        description_locked: true,
        masked_display: '',
        masked_segments: [],
        value_summary: '',
        segment_count: 0,
        decrypt_failed: false,
        decrypt_error: '',
        updated_at: null,
      },
      {
        key: 'OCR_PROVIDER',
        value: 'auto',
        category: 'ocr',
        description: 'OCR 引擎选择',
        is_secret: false,
        is_active: true,
        has_value: true,
        value_kind: 'enum',
        options: [
          { value: 'auto', label: '自动' },
          { value: 'paddleocr_api', label: 'PaddleOCR 云端 API' },
        ],
        boolean_values: [],
        is_multi_key: false,
        description_locked: true,
        masked_display: '',
        masked_segments: [],
        value_summary: '',
        segment_count: 0,
        decrypt_failed: false,
        decrypt_error: '',
        updated_at: null,
      },
      {
        key: 'PADDLEOCR_API_TOKEN',
        value: '******',
        category: 'ocr',
        description: 'PaddleOCR API Token',
        is_secret: true,
        is_active: true,
        has_value: true,
        value_kind: 'multi_key',
        options: [],
        boolean_values: [],
        is_multi_key: true,
        description_locked: true,
        masked_display: '已配置 2 个值',
        masked_segments: ['tok1****aaaa', 'tok2****bbbb'],
        value_summary: '共 2 个值（每个 12 字符）',
        segment_count: 2,
        decrypt_failed: false,
        decrypt_error: '',
        updated_at: '2026-12-28T08:00:00Z',
      },
    ],
  },
  {
    category: 'email',
    label: '邮件配置',
    items: [
      {
        key: 'EMAIL_HOST',
        value: '',
        category: 'email',
        description: '',
        is_secret: false,
        is_active: false,
        has_value: false,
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
        updated_at: null,
      },
      {
        key: 'EMAIL_HOST_PASSWORD',
        value: '******',
        category: 'email',
        description: '邮箱授权码',
        is_secret: true,
        is_active: true,
        has_value: true,
        value_kind: 'secret',
        options: [],
        boolean_values: [],
        is_multi_key: false,
        description_locked: false,
        masked_display: '密文无法解密',
        masked_segments: [],
        value_summary: '无法解密',
        segment_count: 0,
        decrypt_failed: true,
        decrypt_error: '主密钥不匹配',
        updated_at: null,
      },
    ],
  },
]

function WorkspaceHarness({
  groups = MOCK_GROUPS,
  loading = false,
  error = null as unknown,
  initialCategory = null as string | null,
  focusSearchSeq = 0,
  onRetry = vi.fn(),
}) {
  const [query, setQuery] = useState('')
  const [cat, setCat] = useState<string | null>(initialCategory)
  return (
    <SystemConfigWorkspace
      groups={groups}
      categories={[
        { value: 'ocr', label: 'OCR 服务配置' },
        { value: 'email', label: '邮件配置' },
        { value: 'general', label: '通用配置' },
      ]}
      loading={loading}
      error={error}
      onRetry={onRetry}
      activeCategory={cat}
      onSelectCategory={setCat}
      searchQuery={query}
      onSearchQueryChange={setQuery}
      focusSearchSeq={focusSearchSeq}
    />
  )
}

function renderWorkspace(props: Parameters<typeof WorkspaceHarness>[0] = {}) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 } },
  })
  return render(
    <QueryClientProvider client={qc}>
      <WorkspaceHarness {...props} />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText: vi.fn().mockResolvedValue(undefined) },
  })
  stubs.patchSystemConfig.mockResolvedValue(MOCK_GROUPS[0]!.items[0])
  stubs.createSystemConfig.mockResolvedValue({ ...MOCK_GROUPS[0]!.items[0], key: 'CUSTOM_FLAG' })
  stubs.initDefaultSystemConfigs.mockResolvedValue({ success: true, created_count: 2, created_keys: ['A', 'B'] })
  stubs.clearSystemConfigCache.mockResolvedValue({ success: true, cleared_count: 5 })
})

afterEach(cleanup)

describe('SystemConfigWorkspace', () => {
  it('展示分组、复制键名、行内开关与枚举直改，并支持折叠/全部收起', async () => {
    renderWorkspace({ focusSearchSeq: 1 })
    expect(screen.getByText('OCR_JUDGE_ENABLED')).toBeTruthy()
    expect(screen.getByText('已配置 2 个值')).toBeTruthy()

    // 复制键名
    fireEvent.click(screen.getByRole('button', { name: '复制配置键 OCR_JUDGE_ENABLED' }))
    await waitFor(() => expect(stubs.toast.success).toHaveBeenCalledWith('已复制 OCR_JUDGE_ENABLED'))

    // 行内开关 & 枚举
    fireEvent.click(screen.getByRole('switch', { name: '切换 OCR_JUDGE_ENABLED' }))
    await waitFor(() => expect(stubs.patchSystemConfig).toHaveBeenCalledWith('OCR_JUDGE_ENABLED', { value: '1' }))

    fireEvent.change(screen.getByLabelText('选择 OCR_PROVIDER'), { target: { value: 'paddleocr_api' } })
    await waitFor(() => expect(stubs.patchSystemConfig).toHaveBeenCalledWith('OCR_PROVIDER', { value: 'paddleocr_api' }))

    // 全部收起 & 单组展开
    fireEvent.click(screen.getByTitle('全部收起'))
    expect(screen.queryByText('OCR_JUDGE_ENABLED')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /OCR 服务配置/ }))
    expect(screen.getByText('OCR_JUDGE_ENABLED')).toBeTruthy()
  })

  it('支持单分类视图返回、搜索清除、状态筛选胶囊与空筛选重置', () => {
    renderWorkspace({ initialCategory: 'email' })
    expect(screen.getByText('EMAIL_HOST')).toBeTruthy()
    expect(screen.getByText('密文无法解密')).toBeTruthy()

    // 返回全部配置
    fireEvent.click(screen.getByRole('button', { name: /全部配置/ }))
    expect(screen.getByText('OCR_JUDGE_ENABLED')).toBeTruthy()

    // 筛选：解密异常
    fireEvent.click(screen.getByRole('button', { name: /解密异常/ }))
    expect(screen.getByText('EMAIL_HOST_PASSWORD')).toBeTruthy()
    expect(screen.queryByText('OCR_JUDGE_ENABLED')).toBeNull()

    // 搜索无结果 → 清除筛选
    fireEvent.change(screen.getByLabelText('搜索系统配置'), { target: { value: 'NO_MATCH_XYZ' } })
    expect(screen.getByText('当前筛选条件下没有匹配的配置项')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '清除筛选并查看全部' }))
    expect(screen.getByText('OCR_JUDGE_ENABLED')).toBeTruthy()

    // 清除搜索按钮
    fireEvent.change(screen.getByLabelText('搜索系统配置'), { target: { value: 'PADDLEOCR' } })
    fireEvent.click(screen.getByRole('button', { name: '清除搜索' }))
    expect((screen.getByLabelText('搜索系统配置') as HTMLInputElement).value).toBe('')
  })

  it('覆盖加载态、错误态重试与空列表初始化默认配置入口', async () => {
    const onRetry = vi.fn()
    const { unmount } = renderWorkspace({ loading: true })
    expect(screen.getByText('正在加载系统配置…')).toBeTruthy()
    unmount()

    const { unmount: unmountErr } = renderWorkspace({ error: new Error('无权限'), onRetry })
    fireEvent.click(screen.getByRole('button', { name: '重新加载' }))
    expect(onRetry).toHaveBeenCalled()
    unmountErr()

    renderWorkspace({ groups: [] })
    fireEvent.click(screen.getByRole('button', { name: '初始化默认配置' }))
    await waitFor(() => expect(stubs.initDefaultSystemConfigs).toHaveBeenCalled())
  })

  it('编辑多 Key 敏感项与新增自定义配置弹窗完整校验流', async () => {
    renderWorkspace()
    fireEvent.click(screen.getByRole('button', { name: '编辑 PADDLEOCR_API_TOKEN' }))
    expect(await screen.findByText('tok1****aaaa')).toBeTruthy()
    fireEvent.change(screen.getByLabelText('替换配置值'), { target: { value: 'k1\nk2' } })
    expect(screen.getByText('将写入 2 个 Key')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }))
    await waitFor(() =>
      expect(stubs.patchSystemConfig).toHaveBeenCalledWith('PADDLEOCR_API_TOKEN', { value: 'k1\nk2' }),
    )

    // 新增弹窗：非法键名 + 敏感切换 + 掩码阻断 + 正常提交
    fireEvent.click(screen.getByRole('button', { name: /新增配置/ }))
    const keyInput = await screen.findByLabelText('配置键名')
    fireEvent.blur(keyInput)
    expect(screen.getByText('请填写配置键名。')).toBeTruthy()

    fireEvent.change(keyInput, { target: { value: 'BAD KEY!' } })
    expect(screen.getByText(/仅允许大写字母/)).toBeTruthy()

    fireEvent.change(keyInput, { target: { value: 'custom_secret' } })
    fireEvent.click(screen.getByRole('switch', { name: /标记为敏感配置/ }))
    fireEvent.change(screen.getByLabelText('初始值'), { target: { value: '******' } })
    fireEvent.click(screen.getByRole('button', { name: '创建配置' }))
    expect(screen.getByText(/不能把掩码/)).toBeTruthy()

    fireEvent.change(screen.getByLabelText('初始值'), { target: { value: 'real-token' } })
    fireEvent.click(screen.getByRole('button', { name: '创建配置' }))
    await waitFor(() =>
      expect(stubs.createSystemConfig).toHaveBeenCalledWith({
        key: 'CUSTOM_SECRET',
        value: 'real-token',
        category: 'general',
        description: '',
        is_secret: true,
      }),
    )
  })

  it('连续并发修改多个行内配置时独立锁定各自控件，互不提前解锁', async () => {
    let resolveFirst!: (val: unknown) => void
    let resolveSecond!: (val: unknown) => void
    stubs.patchSystemConfig
      .mockImplementationOnce(
        () =>
          new Promise((res) => {
            resolveFirst = res
          }),
      )
      .mockImplementationOnce(
        () =>
          new Promise((res) => {
            resolveSecond = res
          }),
      )

    renderWorkspace()
    const judgeSwitch = screen.getByRole('switch', { name: '切换 OCR_JUDGE_ENABLED' }) as HTMLButtonElement
    const providerSelect = screen.getByLabelText('选择 OCR_PROVIDER') as HTMLSelectElement

    fireEvent.click(judgeSwitch)
    fireEvent.change(providerSelect, { target: { value: 'paddleocr_api' } })

    // 两个请求同时在途：两个控件均应处于 disabled
    await waitFor(() => {
      expect(judgeSwitch.disabled).toBe(true)
      expect(providerSelect.disabled).toBe(true)
    })

    // 仅完成第一个请求：第一个解锁，第二个仍保持 disabled
    resolveFirst({ ...MOCK_GROUPS[0]!.items[0], value: '1' })
    await waitFor(() => {
      expect(judgeSwitch.disabled).toBe(false)
      expect(providerSelect.disabled).toBe(true)
    })

    // 完成第二个请求：第二个也解锁
    resolveSecond({ ...MOCK_GROUPS[0]!.items[1], value: 'paddleocr_api' })
    await waitFor(() => {
      expect(providerSelect.disabled).toBe(false)
    })
  })
})
