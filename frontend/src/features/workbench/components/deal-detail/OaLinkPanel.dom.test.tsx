// @vitest-environment jsdom
/**
 * 「导入 OA 案号」面板（`OaLinkPanel`）。
 *
 * 钉四件律师能感知的事：
 * 1. 唯一命中：toast 成功 + 写回后调 onLinked + 收起；
 * 2. 多命中：**不自动挑**，列出候选让律师点「用这个」再写回；
 * 3. 零命中：只报错，不调用 onLinked/onClose（别把失败当成功关掉）；
 * 4. 重新查询会清掉上一次的多命中候选（否则会拿旧 guid 绑错案），
 *    改输入框内容也一样清。
 */

import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({ linkContractToOa: vi.fn() }))
vi.mock('../../api', () => api)

const toastMock = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))
vi.mock('sonner', () => ({ toast: toastMock }))

import { OaLinkPanel } from './OaLinkPanel'

function setup(over: { defaultCaseNo?: string | null } = {}) {
  const onLinked = vi.fn()
  const onClose = vi.fn()
  render(<OaLinkPanel contractId={7} defaultCaseNo={over.defaultCaseNo ?? '（20XX）粤01民初1号'} onLinked={onLinked} onClose={onClose} />)
  return { onLinked, onClose }
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('唯一命中', () => {
  it('查询成功：toast + onLinked + onClose', async () => {
    api.linkContractToOa.mockResolvedValue({ matched: 1, case_number: '20XXOA0001', guids: [] })
    const { onLinked, onClose } = setup()
    fireEvent.click(screen.getByRole('button', { name: /查询并写回/ }))
    await waitFor(() => expect(onLinked).toHaveBeenCalledTimes(1))
    expect(onClose).toHaveBeenCalledTimes(1)
    expect(toastMock.success).toHaveBeenCalled()
  })

  it('按案号查询会 trim 并只传 caseNo', async () => {
    api.linkContractToOa.mockResolvedValue({ matched: 1, case_number: 'X', guids: [] })
    setup({ defaultCaseNo: '  ABC  ' })
    fireEvent.click(screen.getByRole('button', { name: /查询并写回/ }))
    await waitFor(() => expect(api.linkContractToOa).toHaveBeenCalledWith(7, { caseNo: 'ABC' }))
  })
})

describe('多命中', () => {
  it('列出候选，点「用这个」用 guid 写回', async () => {
    api.linkContractToOa
      .mockResolvedValueOnce({ matched: 2, guids: ['g-1', 'g-2'] })
      .mockResolvedValueOnce({ matched: 1, case_number: '20XXOA0002', guids: [] })
    const { onLinked, onClose } = setup()
    fireEvent.click(screen.getByRole('button', { name: /查询并写回/ }))
    await waitFor(() => expect(screen.getByText('g-1')).toBeTruthy())
    fireEvent.click(screen.getAllByRole('button', { name: '用这个' })[1]!)
    await waitFor(() => expect(api.linkContractToOa).toHaveBeenLastCalledWith(7, { guid: 'g-2' }))
    expect(onLinked).toHaveBeenCalled()
    expect(onClose).toHaveBeenCalled()
  })

  it('重新查询会先清候选（防拿旧 guid 绑错案）', async () => {
    api.linkContractToOa
      .mockResolvedValueOnce({ matched: 2, guids: ['g-1', 'g-2'] })
      .mockResolvedValueOnce({ matched: 0, guids: [] })
    setup()
    fireEvent.click(screen.getByRole('button', { name: /查询并写回/ }))
    await waitFor(() => expect(screen.getByText('g-1')).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: /查询并写回/ }))
    await waitFor(() => expect(screen.queryByText('g-1')).toBeNull())
    expect(screen.getByText('OA 里没有找到这个案号对应的案件')).toBeTruthy()
  })

  it('改输入框内容清候选', async () => {
    api.linkContractToOa.mockResolvedValueOnce({ matched: 2, guids: ['g-1', 'g-2'] })
    setup()
    fireEvent.click(screen.getByRole('button', { name: /查询并写回/ }))
    await waitFor(() => expect(screen.getByText('g-1')).toBeTruthy())
    fireEvent.change(screen.getByPlaceholderText(/律所 OA 案号/), { target: { value: '新案号' } })
    expect(screen.queryByText('g-1')).toBeNull()
  })
})

describe('零命中与失败', () => {
  it('零命中只报错，不关面板', async () => {
    api.linkContractToOa.mockResolvedValue({ matched: 0, guids: [] })
    const { onLinked, onClose } = setup()
    fireEvent.click(screen.getByRole('button', { name: /查询并写回/ }))
    await waitFor(() => expect(screen.getByText('OA 里没有找到这个案号对应的案件')).toBeTruthy())
    expect(onLinked).not.toHaveBeenCalled()
    expect(onClose).not.toHaveBeenCalled()
  })

  it('接口抛错显示 errMessage 文案', async () => {
    api.linkContractToOa.mockRejectedValue(new Error('boom'))
    setup()
    fireEvent.click(screen.getByRole('button', { name: /查询并写回/ }))
    await waitFor(() => expect(screen.getByText('boom')).toBeTruthy())
  })

  it('空案号时按钮禁用', () => {
    setup({ defaultCaseNo: '' })
    expect((screen.getByRole('button', { name: /查询并写回/ }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('回车也能查询，但空案号回车不触发', async () => {
    api.linkContractToOa.mockResolvedValue({ matched: 0, guids: [] })
    setup({ defaultCaseNo: '' })
    fireEvent.keyDown(screen.getByPlaceholderText(/律所 OA 案号/), { key: 'Enter' })
    expect(api.linkContractToOa).not.toHaveBeenCalled()
    fireEvent.change(screen.getByPlaceholderText(/律所 OA 案号/), { target: { value: 'ABC' } })
    fireEvent.keyDown(screen.getByPlaceholderText(/律所 OA 案号/), { key: 'Enter' })
    await waitFor(() => expect(api.linkContractToOa).toHaveBeenCalledWith(7, { caseNo: 'ABC' }))
  })

  it('「收起」调 onClose', () => {
    const { onClose } = setup()
    fireEvent.click(screen.getByRole('button', { name: '收起' }))
    expect(onClose).toHaveBeenCalledTimes(1)
  })
})
