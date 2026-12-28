// @vitest-environment jsdom
/**
 * SettingsPage 工作台壳层 + SettingsRail + CategoryIcon 测试（jsdom）。
 */
import { Suspense } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const stubs = vi.hoisted(() => ({
  user: { id: 1, username: 'lawyer', is_admin: false } as { id: number; username: string; is_admin?: boolean },
  fetchSystemConfigs: vi.fn(),
}))

vi.mock('@/features/auth', () => ({
  BindingsPanelLazy: () => <div data-testid="bindings-panel">账号绑定面板</div>,
  useAuth: (selector: (s: { user: typeof stubs.user }) => unknown) => selector({ user: stubs.user }),
}))
vi.mock('./SystemStatus', () => ({
  SystemStatus: () => <div data-testid="system-status">系统状态卡</div>,
}))
vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api')>()
  return {
    ...actual,
    fetchSystemConfigs: stubs.fetchSystemConfigs,
  }
})

import { CategoryIcon } from './category-icons'
import { SettingsPage } from './SettingsPage'

function renderPage(initialEntry = '/settings') {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 } },
  })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Suspense fallback={null}>
          <SettingsPage />
        </Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  stubs.user = { id: 1, username: 'lawyer', is_admin: false }
  stubs.fetchSystemConfigs.mockResolvedValue({
    groups: [
      {
        category: 'ocr',
        label: 'OCR 服务配置',
        items: [
          {
            key: 'OCR_PROVIDER',
            value: 'paddleocr_api',
            category: 'ocr',
            description: 'OCR 引擎选择',
            is_secret: false,
            is_active: true,
            has_value: true,
            value_kind: 'enum',
            options: [{ value: 'paddleocr_api', label: 'PaddleOCR 云端 API' }],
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
        ],
      },
      {
        category: 'feishu',
        label: '飞书配置',
        items: [
          {
            key: 'FEISHU_APP_ID',
            value: '',
            category: 'feishu',
            description: '飞书 App ID',
            is_secret: false,
            is_active: true,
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
        ],
      },
    ],
    categories: [
      { value: 'ocr', label: 'OCR 服务配置' },
      { value: 'feishu', label: '飞书配置' },
    ],
  })
})

afterEach(cleanup)

describe('SettingsPage', () => {
  it('普通律师默认渲染外观与系统状态，且支持切换账号与安全分区', () => {
    renderPage()
    expect(screen.getByRole('heading', { level: 1, name: '设置' })).toBeTruthy()
    expect(screen.getByRole('heading', { level: 2, name: '系统状态' })).toBeTruthy()
    expect(screen.getByTestId('system-status')).toBeTruthy()
    expect(screen.getByText(/不在后台轮询/)).toBeTruthy()
    expect(stubs.fetchSystemConfigs).not.toHaveBeenCalled()

    // 切到账号与安全，再切回常规与状态
    fireEvent.click(screen.getAllByRole('button', { name: '账号与安全' })[0]!)
    expect(screen.getByTestId('bindings-panel')).toBeTruthy()
    fireEvent.click(screen.getAllByRole('button', { name: '常规与状态' })[0]!)
    expect(screen.getByTestId('system-status')).toBeTruthy()
  })

  it('带 ?bound=feishu 回调参数时自动进入账号与安全分区', () => {
    renderPage('/settings?bound=feishu')
    expect(screen.getByTestId('bindings-panel')).toBeTruthy()
  })

  it('普通律师直达 ?section=config 显示权限拦截并可一键返回常规设置', () => {
    renderPage('/settings?section=config')
    expect(screen.getByText('仅系统管理员可访问系统配置')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '返回常规与状态' }))
    expect(screen.getByTestId('system-status')).toBeTruthy()
  })

  it('管理员支持目录点击、速览卡直达分类、顶部搜索按钮与 `/` 快捷键跳转', async () => {
    stubs.user = { id: 1, username: 'admin', is_admin: true }
    renderPage('/settings')
    expect(screen.getByText('系统管理员')).toBeTruthy()
    expect(await screen.findByText('系统配置中心')).toBeTruthy()

    // 速览卡点击分类胶囊直达单分类（等配置接口返回后渲染出分类按钮）
    const feishuButtons = await screen.findAllByRole('button', { name: /飞书/ })
    fireEvent.click(feishuButtons[0]!)
    expect(await screen.findByText('FEISHU_APP_ID')).toBeTruthy()

    // 窄屏分类下拉切到 ocr
    fireEvent.change(screen.getByLabelText('选择系统配置分类'), { target: { value: 'ocr' } })
    expect(await screen.findByText('OCR_PROVIDER')).toBeTruthy()

    // 回到常规，按 `/` 快捷键直接进入系统配置搜索
    fireEvent.click(screen.getAllByRole('button', { name: '常规与状态' })[0]!)
    fireEvent.keyDown(window, { key: '/' })
    expect(await screen.findByLabelText('搜索系统配置')).toBeTruthy()

    // 顶部搜索按钮与左侧「全部配置」均可正常切换
    fireEvent.click(screen.getByRole('button', { name: /搜索系统配置/ }))
    fireEvent.click(screen.getAllByRole('button', { name: /全部配置/ })[0]!)
    expect(screen.getByText('OCR_PROVIDER')).toBeTruthy()
  })

  it('CategoryIcon 覆盖所有已知后端分类及未知兜底分类', () => {
    const cats = [
      'feishu',
      'dingtalk',
      'wechat_work',
      'wechat_local',
      'telegram',
      'court_sms',
      'email',
      'ocr',
      'onlyoffice',
      'document_parsing',
      'ai',
      'llm',
      'enterprise_data',
      'scraper',
      'cloud_storage',
      'general',
      'unknown_cat',
    ]
    const { container } = render(
      <div>
        {cats.map((c) => (
          <CategoryIcon key={c} category={c} />
        ))}
      </div>,
    )
    expect(container.querySelectorAll('svg')).toHaveLength(cats.length)
  })
})
