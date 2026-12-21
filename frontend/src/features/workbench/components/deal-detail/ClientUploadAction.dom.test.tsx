// @vitest-environment jsdom
/**
 * 「客户上传」行内动作与生成链接弹窗（现已并入页头动作区）。
 *
 * 这张卡的全部风险都在弹窗里：链接**只显示一次**、标题空着要拦住、作废要就地更新
 * 那一行。另外两条是落点规则带来的：
 * - 客户上传统一进「客户资料」（日期子目录由后端建），所以前端**不再传**
 *   `target_subpath`——传了反而会让人以为还能挑栏；
 * - 项目没绑定文件夹 → 客户上传无处落地，按钮直接禁用并把原因写在 tooltip 上。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({
  getContractFolderBinding: vi.fn(),
}))
const linksMock = vi.hoisted(() => ({
  buildUploadShareUrl: vi.fn((token: string) => `https://share/${token}`),
  createProjectUploadLink: vi.fn(),
  listProjectUploadLinks: vi.fn(),
  revokeProjectUploadLink: vi.fn(),
}))
const toastMock = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))
const clipboardMock = vi.hoisted(() => ({ copyText: vi.fn() }))

vi.mock('../../api', () => apiMock)
vi.mock('../../api/upload-links', () => linksMock)
vi.mock('sonner', () => ({ toast: toastMock }))
vi.mock('@/lib/clipboard', () => clipboardMock)

import type { WorkbenchDeal } from '../../types'

import { ClientUploadAction } from './ClientUploadAction'

const deal = {
  id: 42,
  client: '示例委托人',
  parties: { client: '示例委托人', opposing: '示例对方' },
} as unknown as WorkbenchDeal

beforeEach(() => {
  apiMock.getContractFolderBinding.mockReset().mockResolvedValue({ id: 1, contract_id: 42 })
  linksMock.createProjectUploadLink.mockReset()
  linksMock.listProjectUploadLinks.mockReset().mockResolvedValue([])
  linksMock.revokeProjectUploadLink.mockReset()
  toastMock.success.mockReset()
  toastMock.error.mockReset()
  clipboardMock.copyText.mockReset()
})

describe('ClientUploadAction', () => {
  it('默认只显示入口，弹窗按需挂载', async () => {
    render(<ClientUploadAction deal={deal} />)

    expect(screen.getByText('客户上传')).toBeTruthy()
    expect(screen.queryByText('客户上传链接')).toBeNull()

    fireEvent.click(screen.getByText('客户上传'))

    expect(await screen.findByText('客户上传链接')).toBeTruthy()
    // 落点不给选：弹窗只说明「会落到 客户资料/<日期>-…」
    expect(screen.getByText(/客户资料\//)).toBeTruthy()
  })

  it('没绑定文件夹：按钮禁用 + tooltip 写出原因（不让人填完弹窗才被拒）', async () => {
    apiMock.getContractFolderBinding.mockResolvedValue(null)
    render(<ClientUploadAction deal={deal} />)

    const btn = screen.getByText('客户上传').closest('button') as HTMLButtonElement
    await waitFor(() => expect(btn.disabled).toBe(true))
    expect(btn.parentElement?.getAttribute('title')).toContain('本项目还没绑定文件夹')
  })

  it('标题为空时拦住，不调后端', async () => {
    render(<ClientUploadAction deal={deal} />)
    fireEvent.click(screen.getByText('客户上传'))

    const title = await screen.findByDisplayValue('示例委托人')
    fireEvent.change(title, { target: { value: '   ' } })
    fireEvent.click(screen.getByText('生成链接'))

    await waitFor(() => expect(toastMock.error).toHaveBeenCalledWith('请填写链接标题'))
    expect(linksMock.createProjectUploadLink).not.toHaveBeenCalled()
  })

  it('生成成功后显示一次性链接，并能复制', async () => {
    linksMock.createProjectUploadLink.mockResolvedValue({ id: 1, token: 'tk', status: 'active' })
    clipboardMock.copyText.mockResolvedValue(true)

    render(<ClientUploadAction deal={deal} />)
    fireEvent.click(screen.getByText('客户上传'))
    await screen.findByText('客户上传链接')

    fireEvent.click(screen.getByText('生成链接'))

    expect(await screen.findByDisplayValue('https://share/tk')).toBeTruthy()
    expect(linksMock.createProjectUploadLink).toHaveBeenCalledWith(
      expect.objectContaining({ contract_id: 42, client_name: '示例委托人', expires_days: 30 }),
    )

    fireEvent.click(screen.getByText('复制'))
    await waitFor(() => expect(clipboardMock.copyText).toHaveBeenCalledWith('https://share/tk'))
    expect(toastMock.success).toHaveBeenCalledWith('已复制')
  })

  it('复制失败给出手动方案，而不是静默', async () => {
    linksMock.createProjectUploadLink.mockResolvedValue({ id: 1, token: 'tk', status: 'active' })
    clipboardMock.copyText.mockResolvedValue(false)

    render(<ClientUploadAction deal={deal} />)
    fireEvent.click(screen.getByText('客户上传'))
    await screen.findByText('客户上传链接')
    fireEvent.click(screen.getByText('生成链接'))
    await screen.findByDisplayValue('https://share/tk')

    fireEvent.click(screen.getByText('复制'))

    await waitFor(() => expect(toastMock.error).toHaveBeenCalledWith('复制失败，请手动全选复制'))
  })

  it('不再传 target_subpath：落点由后端定（客户资料 + 日期子目录）', async () => {
    linksMock.createProjectUploadLink.mockResolvedValue({ id: 2, token: 'x', status: 'active' })

    render(<ClientUploadAction deal={deal} />)
    fireEvent.click(screen.getByText('客户上传'))
    await screen.findByText('客户上传链接')
    fireEvent.click(screen.getByText('生成链接'))

    await waitFor(() => expect(linksMock.createProjectUploadLink).toHaveBeenCalled())
    const payload = linksMock.createProjectUploadLink.mock.calls[0]![0] as Record<string, unknown>
    expect(payload).not.toHaveProperty('target_subpath')
  })

  it('生成失败贴后端原话', async () => {
    linksMock.createProjectUploadLink.mockRejectedValue(new Error('文件夹未绑定'))

    render(<ClientUploadAction deal={deal} />)
    fireEvent.click(screen.getByText('客户上传'))
    await screen.findByText('客户上传链接')
    fireEvent.click(screen.getByText('生成链接'))

    await waitFor(() => expect(toastMock.error).toHaveBeenCalledWith('文件夹未绑定'))
  })

  it('绑定查询/列表接口失败不阻断打开弹窗', async () => {
    apiMock.getContractFolderBinding.mockRejectedValue(new Error('未绑定'))
    linksMock.listProjectUploadLinks.mockRejectedValue(new Error('boom'))

    render(<ClientUploadAction deal={deal} />)
    fireEvent.click(screen.getByText('客户上传'))

    expect(await screen.findByText('客户上传链接')).toBeTruthy()
  })

  it('已生成链接列表读取失败：报错 + 可重试，不与「没有链接」混同', async () => {
    linksMock.listProjectUploadLinks
      .mockRejectedValueOnce(new Error('500'))
      .mockResolvedValue([{ id: 9, title: '示例已发链接', target_subpath: '', state: 'open' }])

    render(<ClientUploadAction deal={deal} />)
    fireEvent.click(screen.getByText('客户上传'))

    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toContain('500')

    fireEvent.click(screen.getByText('重试'))

    expect(await screen.findByText('示例已发链接')).toBeTruthy()
    expect(linksMock.listProjectUploadLinks).toHaveBeenCalledTimes(2)
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('把每个输入都改一遍：标题/说明/有效期都能动（onChange 不能是死回路）', async () => {
    linksMock.createProjectUploadLink.mockResolvedValue({ id: 3, token: 'z', status: 'active' })

    render(<ClientUploadAction deal={deal} />)
    fireEvent.click(screen.getByText('客户上传'))
    await screen.findByText('客户上传链接')

    fireEvent.change(screen.getByDisplayValue('示例委托人'), { target: { value: '新标题' } })
    fireEvent.change(screen.getByDisplayValue(/请上传本次材料/), { target: { value: '新说明' } })
    fireEvent.change(screen.getByDisplayValue('30 天'), { target: { value: '7' } })
    fireEvent.click(screen.getByText('生成链接'))

    await waitFor(() =>
      expect(linksMock.createProjectUploadLink).toHaveBeenCalledWith(
        expect.objectContaining({ title: '新标题', note: '新说明', expires_days: 7 }),
      ),
    )
  })

})
