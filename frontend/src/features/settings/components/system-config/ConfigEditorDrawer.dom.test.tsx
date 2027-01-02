// @vitest-environment jsdom
/**
 * ConfigEditorDrawer + ConfigValueField + ConfigAdvancedDetails 交互单测（jsdom）。
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const stubs = vi.hoisted(() => ({
  toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() },
}))

vi.mock('sonner', () => ({ toast: stubs.toast }))

import type { SystemConfigCategoryMeta, SystemConfigItem } from '../../types'
import { ConfigEditorDrawer } from './ConfigEditorDrawer'

const CATEGORIES: SystemConfigCategoryMeta[] = [
  { value: 'general', label: '通用配置' },
  { value: 'ocr', label: 'OCR 服务配置' },
  { value: 'email', label: '邮件配置' },
]

function makeItem(overrides: Partial<SystemConfigItem> = {}): SystemConfigItem {
  return {
    key: 'TEST_KEY',
    value: 'hello',
    category: 'general',
    description: '测试说明',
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

beforeEach(() => {
  vi.clearAllMocks()
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText: vi.fn().mockResolvedValue(undefined) },
  })
})

afterEach(cleanup)

describe('ConfigEditorDrawer', () => {
  it('覆盖枚举、布尔、模板占位符与文本编辑及 ⌘S 保存', async () => {
    const onSave = vi.fn().mockResolvedValue(undefined)
    const onClose = vi.fn()

    // 1. 枚举项单选卡
    const { rerender } = render(
      <ConfigEditorDrawer
        item={makeItem({
          key: 'OCR_PROVIDER',
          value: 'auto',
          value_kind: 'enum',
          options: [
            { value: 'auto', label: '自动' },
            { value: 'paddleocr_api', label: 'PaddleOCR 云端 API' },
          ],
        })}
        categoryLabel="OCR 服务配置"
        categories={CATEGORIES}
        saving={false}
        deleting={false}
        onClose={onClose}
        onSave={onSave}
        onDelete={vi.fn().mockResolvedValue(undefined)}
      />,
    )
    fireEvent.click(screen.getByRole('radio', { name: /PaddleOCR 云端 API/ }))
    fireEvent.keyDown(window, { key: 's', metaKey: true })
    await waitFor(() => expect(onSave).toHaveBeenCalledWith('OCR_PROVIDER', { value: 'paddleocr_api' }))

    // 2. 布尔项开关
    onSave.mockClear()
    rerender(
      <ConfigEditorDrawer
        item={makeItem({
          key: 'OCR_JUDGE_ENABLED',
          value: '0',
          value_kind: 'boolean',
          boolean_values: ['1', '0'],
        })}
        categoryLabel="OCR 服务配置"
        categories={CATEGORIES}
        saving={false}
        deleting={false}
        onClose={onClose}
        onSave={onSave}
        onDelete={vi.fn().mockResolvedValue(undefined)}
      />,
    )
    fireEvent.click(screen.getByRole('switch', { name: /当前已关闭/ }))
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }))
    await waitFor(() => expect(onSave).toHaveBeenCalledWith('OCR_JUDGE_ENABLED', { value: '1' }))

    // 3. 模板项一键插入占位符
    onSave.mockClear()
    rerender(
      <ConfigEditorDrawer
        item={makeItem({
          key: 'FILENAME_TEMPLATE_COURT_DOC',
          value: '{title}',
          description: '支持 {title} 与 {date}',
          value_kind: 'template',
        })}
        categoryLabel="法院短信配置"
        categories={CATEGORIES}
        saving={false}
        deleting={false}
        onClose={onClose}
        onSave={onSave}
        onDelete={vi.fn().mockResolvedValue(undefined)}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: '{date}' }))
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }))
    await waitFor(() =>
      expect(onSave).toHaveBeenCalledWith('FILENAME_TEMPLATE_COURT_DOC', { value: '{title}{date}' }),
    )
  })

  it('校验 number / url / 掩码字面量拒绝与敏感项显隐/清空密钥流程', async () => {
    const onSave = vi.fn().mockResolvedValue(undefined)
    const onClose = vi.fn()

    // 1. Number 校验
    const { rerender } = render(
      <ConfigEditorDrawer
        item={makeItem({ key: 'EMAIL_PORT', value: '465', value_kind: 'number' })}
        categoryLabel="邮件配置"
        categories={CATEGORIES}
        saving={false}
        deleting={false}
        onClose={onClose}
        onSave={onSave}
        onDelete={vi.fn().mockResolvedValue(undefined)}
      />,
    )
    const numInput = screen.getByLabelText('配置值')
    fireEvent.change(numInput, { target: { value: '587' } })
    fireEvent.blur(numInput)
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }))
    await waitFor(() => expect(onSave).toHaveBeenCalledWith('EMAIL_PORT', { value: '587' }))

    // 2. URL 校验（非 http/https 与非法串）
    onSave.mockClear()
    rerender(
      <ConfigEditorDrawer
        item={makeItem({ key: 'ONLYOFFICE_DOCSERVER_URL', value: 'http://127.0.0.1:9980', value_kind: 'url' })}
        categoryLabel="OnlyOffice"
        categories={CATEGORIES}
        saving={false}
        deleting={false}
        onClose={onClose}
        onSave={onSave}
        onDelete={vi.fn().mockResolvedValue(undefined)}
      />,
    )
    const urlInput = screen.getByLabelText('配置值')
    fireEvent.change(urlInput, { target: { value: 'not-a-url' } })
    fireEvent.blur(urlInput)
    expect(screen.getByText(/URL 格式不正确/)).toBeTruthy()
    fireEvent.change(urlInput, { target: { value: 'ftp://example.com' } })
    expect(screen.getByRole('alert').textContent).toContain('请输入以 http:// 或 https:// 开头的完整地址')
    fireEvent.change(urlInput, { target: { value: 'https://docs.example.com' } })
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }))
    await waitFor(() =>
      expect(onSave).toHaveBeenCalledWith('ONLYOFFICE_DOCSERVER_URL', { value: 'https://docs.example.com' }),
    )

    // 3. Secret 显隐 + 拒绝 ****** + 清空密钥确认
    onSave.mockClear()
    rerender(
      <ConfigEditorDrawer
        item={makeItem({
          key: 'EMAIL_HOST_PASSWORD',
          value: '******',
          is_secret: true,
          value_kind: 'secret',
          masked_display: 'ab****cd',
          masked_segments: ['ab****cd'],
          value_summary: '长度 10 字符',
        })}
        categoryLabel="邮件配置"
        categories={CATEGORIES}
        saving={false}
        deleting={false}
        onClose={onClose}
        onSave={onSave}
        onDelete={vi.fn().mockResolvedValue(undefined)}
      />,
    )
    const secretInput = screen.getByLabelText('替换配置值') as HTMLInputElement
    expect(secretInput.type).toBe('password')
    fireEvent.click(screen.getByRole('button', { name: '显示输入内容' }))
    expect(secretInput.type).toBe('text')

    fireEvent.change(secretInput, { target: { value: '******' } })
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }))
    expect(screen.getByText(/不能把掩码/)).toBeTruthy()
    expect(onSave).not.toHaveBeenCalled()

    // 清空密钥确认弹窗
    fireEvent.click(screen.getByRole('button', { name: '清空密钥' }))
    fireEvent.click(await screen.findByRole('button', { name: '确认清空' }))
    await waitFor(() => expect(onSave).toHaveBeenCalledWith('EMAIL_HOST_PASSWORD', { value: '' }))
  })

  it('支持复制键名、编辑说明与高级面板（分类/启停/敏感升级/删除确认）与解密异常提示', async () => {
    const onSave = vi.fn().mockResolvedValue(undefined)
    const onDelete = vi.fn().mockResolvedValue(undefined)

    const { rerender } = render(
      <ConfigEditorDrawer
        item={makeItem({ key: 'CUSTOM_TEXT', value: 'old', description: '旧说明' })}
        categoryLabel="通用配置"
        categories={CATEGORIES}
        saving={false}
        deleting={false}
        onClose={vi.fn()}
        onSave={onSave}
        onDelete={onDelete}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /复制键名/ }))
    await waitFor(() => expect(stubs.toast.success).toHaveBeenCalledWith('已复制 CUSTOM_TEXT'))

    fireEvent.change(screen.getByLabelText('配置说明'), { target: { value: '新说明' } })
    fireEvent.change(screen.getByLabelText('配置值'), { target: { value: 'new' } })
    fireEvent.change(screen.getByLabelText('所属分类'), { target: { value: 'email' } })
    fireEvent.click(screen.getByRole('switch', { name: /启用此配置项/ }))
    fireEvent.click(screen.getByRole('switch', { name: /升级为敏感配置/ }))
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }))

    await waitFor(() =>
      expect(onSave).toHaveBeenCalledWith('CUSTOM_TEXT', {
        value: 'new',
        description: '新说明',
        category: 'email',
        is_active: false,
        is_secret: true,
      }),
    )

    // 删除确认 + 解密异常态
    rerender(
      <ConfigEditorDrawer
        item={makeItem({
          key: 'BROKEN_SECRET',
          is_secret: true,
          value: '******',
          value_kind: 'secret',
          decrypt_failed: true,
          decrypt_error: '密文与主密钥不匹配',
        })}
        categoryLabel="通用配置"
        categories={CATEGORIES}
        saving={false}
        deleting={false}
        onClose={vi.fn()}
        onSave={onSave}
        onDelete={onDelete}
      />,
    )
    expect(screen.getByText('现有密文无法解密')).toBeTruthy()
    expect(screen.getByText('密文与主密钥不匹配')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /删除/ }))
    fireEvent.click(await screen.findByRole('button', { name: '确认删除' }))
    await waitFor(() => expect(onDelete).toHaveBeenCalledWith('BROKEN_SECRET'))
  })

  it('同 key 列表刷新时不冲掉未保存草稿；无未保存修改时自动同步最新服务端值', () => {
    const initial = makeItem({ key: 'SYNC_KEY', value: 'v1', updated_at: '2026-12-28T08:00:00Z' })
    const { rerender } = render(
      <ConfigEditorDrawer
        item={initial}
        categoryLabel="通用配置"
        categories={CATEGORIES}
        saving={false}
        deleting={false}
        onClose={vi.fn()}
        onSave={vi.fn().mockResolvedValue(undefined)}
        onDelete={vi.fn().mockResolvedValue(undefined)}
      />,
    )

    // 1. 用户未改内容，服务端更新到 v2 → 自动同步最新值
    rerender(
      <ConfigEditorDrawer
        item={makeItem({ key: 'SYNC_KEY', value: 'v2', updated_at: '2026-12-28T08:05:00Z' })}
        categoryLabel="通用配置"
        categories={CATEGORIES}
        saving={false}
        deleting={false}
        onClose={vi.fn()}
        onSave={vi.fn().mockResolvedValue(undefined)}
        onDelete={vi.fn().mockResolvedValue(undefined)}
      />,
    )
    expect((screen.getByLabelText('配置值') as HTMLInputElement).value).toBe('v2')

    // 2. 用户编辑草稿为 draft-local，此时收到同值新引用刷新 → 草稿保留且不误报外部更新
    fireEvent.change(screen.getByLabelText('配置值'), { target: { value: 'draft-local' } })
    rerender(
      <ConfigEditorDrawer
        item={makeItem({ key: 'SYNC_KEY', value: 'v2', updated_at: '2026-12-28T08:05:00Z' })}
        categoryLabel="通用配置"
        categories={CATEGORIES}
        saving={false}
        deleting={false}
        onClose={vi.fn()}
        onSave={vi.fn().mockResolvedValue(undefined)}
        onDelete={vi.fn().mockResolvedValue(undefined)}
      />,
    )
    expect((screen.getByLabelText('配置值') as HTMLInputElement).value).toBe('draft-local')
    expect(screen.getByText('有未保存更改（⌘S 保存）')).toBeTruthy()

    // 3. 此时服务端被别处改为 v3 → 保留 draft-local 并在底栏提示覆盖风险
    rerender(
      <ConfigEditorDrawer
        item={makeItem({ key: 'SYNC_KEY', value: 'v3', updated_at: '2026-12-28T08:10:00Z' })}
        categoryLabel="通用配置"
        categories={CATEGORIES}
        saving={false}
        deleting={false}
        onClose={vi.fn()}
        onSave={vi.fn().mockResolvedValue(undefined)}
        onDelete={vi.fn().mockResolvedValue(undefined)}
      />,
    )
    expect((screen.getByLabelText('配置值') as HTMLInputElement).value).toBe('draft-local')
    expect(screen.getByText('配置已在别处更新，保存将覆盖最新值（⌘S 保存）')).toBeTruthy()
  })
})
