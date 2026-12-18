// @vitest-environment jsdom
/**
 * 财产线索新建 / 编辑表单（`PropertyClueForm`）。
 *
 * 钉四件口径：
 * 1. 新建按 `bank` 抓一次模板骨架并预填，模板失败只给灰字提示、不拦保存；
 * 2. 切类型时「已经动过笔的内容」不被骨架吃掉，内容为空 / 还是上次骨架才替换；
 * 3. 编辑既有线索原样用它的 `clue_type`（未知类型也原样保留，不吞成 bank）；
 * 4. 保存走 create（新建）/ update（编辑），成功 toast + onSaved + onClose；
 *    失败显示 errMessage 文案。
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  createPropertyClue: vi.fn(),
  updatePropertyClue: vi.fn(),
  getPropertyClueTemplate: vi.fn(),
}))
vi.mock('../../api', () => api)

const toastMock = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))
vi.mock('sonner', () => ({ toast: toastMock }))

import type { PropertyClue } from '../../types'

async function loadForm() {
  vi.resetModules()
  const mod = await import('./PropertyClueForm')
  return mod.PropertyClueForm
}

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>
}

function clue(over: Partial<PropertyClue> = {}): PropertyClue {
  return {
    id: 11,
    clue_type: 'bank',
    clue_type_label: '银行账户',
    content: '开户行：某银行某支行',
    updated_at: '2026-12-04T10:00:00Z',
    attachments: [],
    ...over,
  } as PropertyClue
}

async function setup(clueObj: PropertyClue | null = null) {
  const PropertyClueForm = await loadForm()
  const onClose = vi.fn()
  const onSaved = vi.fn()
  render(<PropertyClueForm partyId={3} clue={clueObj} onClose={onClose} onSaved={onSaved} />, { wrapper })
  return { onClose, onSaved }
}

beforeEach(() => {
  vi.clearAllMocks()
  api.getPropertyClueTemplate.mockResolvedValue({ template: '户名：\n开户行：\n银行账号：' })
  api.createPropertyClue.mockResolvedValue(clue())
  api.updatePropertyClue.mockResolvedValue(clue())
})

describe('新建', () => {
  it('挂载时按 bank 抓模板并预填骨架', async () => {
    await setup()
    await waitFor(() => expect(api.getPropertyClueTemplate).toHaveBeenCalledWith('bank'))
    await waitFor(() => {
      const ta = screen.getByPlaceholderText(/可填写户名/) as HTMLTextAreaElement
      expect(ta.value).toBe('户名：\n开户行：\n银行账号：')
    })
  })

  it('模板失败只提示灰字，不拦保存', async () => {
    api.getPropertyClueTemplate.mockRejectedValue(new Error('x'))
    await setup()
    await waitFor(() => expect(screen.getByText('模板暂时取不到，可直接填写内容')).toBeTruthy())
    fireEvent.change(screen.getByPlaceholderText(/可填写户名/), { target: { value: '手写内容' } })
    fireEvent.click(screen.getByRole('button', { name: '保存' }))
    await waitFor(() => expect(api.createPropertyClue).toHaveBeenCalledWith(3, { clue_type: 'bank', content: '手写内容' }))
  })

  it('保存成功 toast + onSaved + onClose', async () => {
    const { onClose, onSaved } = await setup()
    fireEvent.change(screen.getByPlaceholderText(/可填写户名/), { target: { value: 'A' } })
    fireEvent.click(screen.getByRole('button', { name: '保存' }))
    await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1))
    expect(onClose).toHaveBeenCalledTimes(1)
    expect(toastMock.success).toHaveBeenCalled()
  })

  it('保存失败显示错误文案，不关表单', async () => {
    api.createPropertyClue.mockRejectedValue(new Error('保存炸了'))
    const { onClose, onSaved } = await setup()
    fireEvent.change(screen.getByPlaceholderText(/可填写户名/), { target: { value: 'A' } })
    fireEvent.click(screen.getByRole('button', { name: '保存' }))
    await waitFor(() => expect(screen.getByRole('alert').textContent).toBe('保存炸了'))
    expect(onClose).not.toHaveBeenCalled()
    expect(onSaved).not.toHaveBeenCalled()
  })
})

describe('切类型与骨架', () => {
  it('内容还是上次骨架 → 切类型替换；用户动过笔 → 不替换', async () => {
    api.getPropertyClueTemplate
      .mockResolvedValueOnce({ template: '户名：\n开户行：\n银行账号：' })
      .mockResolvedValueOnce({ template: '支付宝账号：' })
      .mockResolvedValueOnce({ template: '微信账号：' })
    await setup()
    await waitFor(() => {
      const ta = screen.getByPlaceholderText(/可填写户名/) as HTMLTextAreaElement
      expect(ta.value).toContain('户名')
    })
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'alipay' } })
    await waitFor(() => {
      const ta = screen.getByPlaceholderText(/可填写户名/) as HTMLTextAreaElement
      expect(ta.value).toBe('支付宝账号：')
    })
    // 用户改写内容后再切类型 → 内容保留
    fireEvent.change(screen.getByPlaceholderText(/可填写户名/), { target: { value: '我自己写的' } })
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'wechat' } })
    await waitFor(() => expect(api.getPropertyClueTemplate).toHaveBeenCalledWith('wechat'))
    expect((screen.getByPlaceholderText(/可填写户名/) as HTMLTextAreaElement).value).toBe('我自己写的')
  })

  it('新建切类型后保存写的是新类型', async () => {
    await setup()
    await waitFor(() => expect(api.getPropertyClueTemplate).toHaveBeenCalled())
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'real_estate' } })
    fireEvent.change(screen.getByPlaceholderText(/可填写户名/), { target: { value: '房产' } })
    fireEvent.click(screen.getByRole('button', { name: '保存' }))
    await waitFor(() => expect(api.createPropertyClue).toHaveBeenCalledWith(3, { clue_type: 'real_estate', content: '房产' }))
  })
})

describe('编辑', () => {
  it('原样用既有内容，不抓模板', async () => {
    await setup(clue())
    expect((screen.getByPlaceholderText(/可填写户名/) as HTMLTextAreaElement).value).toBe('开户行：某银行某支行')
    expect(api.getPropertyClueTemplate).not.toHaveBeenCalled()
    expect(screen.getByText('编辑财产线索')).toBeTruthy()
  })

  it('未知 clue_type 原样保留并出现在下拉里，保存写回原值', async () => {
    await setup(clue({ clue_type: 'crypto', clue_type_label: undefined }))
    const select = screen.getByRole('combobox') as HTMLSelectElement
    expect(select.value).toBe('crypto')
    fireEvent.click(screen.getByRole('button', { name: '保存' }))
    await waitFor(() => expect(api.updatePropertyClue).toHaveBeenCalledWith(11, { clue_type: 'crypto', content: '开户行：某银行某支行' }))
  })

  it('编辑保存成功 toast 文案是「已保存」', async () => {
    const { onSaved } = await setup(clue())
    fireEvent.click(screen.getByRole('button', { name: '保存' }))
    await waitFor(() => expect(onSaved).toHaveBeenCalled())
    expect(toastMock.success).toHaveBeenCalledWith('线索已保存')
  })
})

describe('取消与提交中', () => {
  it('「取消」调 onClose', async () => {
    const { onClose } = await setup()
    fireEvent.click(screen.getByRole('button', { name: '取消' }))
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('「收起」调 onClose', async () => {
    const { onClose } = await setup()
    fireEvent.click(screen.getByRole('button', { name: '收起' }))
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('保存中按钮文案变「保存中…」且禁用', async () => {
    let resolve!: (v: PropertyClue) => void
    api.createPropertyClue.mockReturnValue(new Promise((r) => { resolve = r }))
    await setup()
    fireEvent.change(screen.getByPlaceholderText(/可填写户名/), { target: { value: 'A' } })
    fireEvent.click(screen.getByRole('button', { name: '保存' }))
    await waitFor(() => expect(screen.getByRole('button', { name: '保存中…' })).toBeTruthy())
    expect((screen.getByRole('button', { name: '保存中…' }) as HTMLButtonElement).disabled).toBe(true)
    resolve(clue())
  })

  it('表单 submit 事件也能保存', async () => {
    await setup()
    fireEvent.change(screen.getByPlaceholderText(/可填写户名/), { target: { value: 'A' } })
    fireEvent.submit(screen.getByRole('button', { name: '保存' }).closest('form')!)
    await waitFor(() => expect(api.createPropertyClue).toHaveBeenCalled())
  })
})
