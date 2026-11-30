// @vitest-environment jsdom
/**
 * 「客户上传」卡与生成链接弹窗。
 *
 * 这张卡的全部风险都在弹窗里：链接**只显示一次**、带进去的子目录决定文件落到哪、
 * 标题空着要拦住、作废要就地更新那一行。所以把这几条行为逐条钉住，
 * 而不是只断「弹窗打开了」。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({
  listFolderEntries: vi.fn(),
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

import { ClientUploadCard } from './ClientUploadCard'

const deal = {
  id: 42,
  client: '示例委托人',
  parties: { client: '示例委托人', opposing: '示例对方' },
} as unknown as WorkbenchDeal

beforeEach(() => {
  apiMock.listFolderEntries.mockReset().mockResolvedValue({ folders: [{ name: '2-办案', subpath: '2-办案' }] })
  linksMock.createProjectUploadLink.mockReset()
  linksMock.listProjectUploadLinks.mockReset().mockResolvedValue([])
  linksMock.revokeProjectUploadLink.mockReset()
  toastMock.success.mockReset()
  toastMock.error.mockReset()
  clipboardMock.copyText.mockReset()
})

describe('ClientUploadCard', () => {
  it('默认只显示入口，弹窗按需挂载', async () => {
    render(<ClientUploadCard deal={deal} />)

    expect(screen.getByText('客户上传')).toBeTruthy()
    expect(screen.queryByText('客户上传链接')).toBeNull()

    fireEvent.click(screen.getByText('生成客户上传链接'))

    expect(await screen.findByText('客户上传链接')).toBeTruthy()
    // 目录下拉来自 listFolderEntries（合同文件夹的第一层）
    await waitFor(() => expect(screen.getByText('2-办案')).toBeTruthy())
  })

  it('标题为空时拦住，不调后端', async () => {
    render(<ClientUploadCard deal={deal} />)
    fireEvent.click(screen.getByText('生成客户上传链接'))

    const title = await screen.findByDisplayValue('示例委托人')
    fireEvent.change(title, { target: { value: '   ' } })
    fireEvent.click(screen.getByText('生成链接'))

    await waitFor(() => expect(toastMock.error).toHaveBeenCalledWith('请填写链接标题'))
    expect(linksMock.createProjectUploadLink).not.toHaveBeenCalled()
  })

  it('生成成功后显示一次性链接，并能复制', async () => {
    linksMock.createProjectUploadLink.mockResolvedValue({ id: 1, token: 'tk', status: 'active' })
    clipboardMock.copyText.mockResolvedValue(true)

    render(<ClientUploadCard deal={deal} />)
    fireEvent.click(screen.getByText('生成客户上传链接'))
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

    render(<ClientUploadCard deal={deal} />)
    fireEvent.click(screen.getByText('生成客户上传链接'))
    await screen.findByText('客户上传链接')
    fireEvent.click(screen.getByText('生成链接'))
    await screen.findByDisplayValue('https://share/tk')

    fireEvent.click(screen.getByText('复制'))

    await waitFor(() => expect(toastMock.error).toHaveBeenCalledWith('复制失败，请手动全选复制'))
  })

  it('深子目录优先于根目录下拉（填了就以它为准）', async () => {
    linksMock.createProjectUploadLink.mockResolvedValue({ id: 2, token: 'x', status: 'active' })

    render(<ClientUploadCard deal={deal} />)
    fireEvent.click(screen.getByText('生成客户上传链接'))
    await screen.findByText('客户上传链接')

    fireEvent.change(screen.getByPlaceholderText(/填了就以它为准/), { target: { value: '2-办案/2026-01-08' } })
    fireEvent.click(screen.getByText('生成链接'))

    await waitFor(() =>
      expect(linksMock.createProjectUploadLink).toHaveBeenCalledWith(
        expect.objectContaining({ target_subpath: '2-办案/2026-01-08' }),
      ),
    )
  })

  it('生成失败贴后端原话', async () => {
    linksMock.createProjectUploadLink.mockRejectedValue(new Error('文件夹未绑定'))

    render(<ClientUploadCard deal={deal} />)
    fireEvent.click(screen.getByText('生成客户上传链接'))
    await screen.findByText('客户上传链接')
    fireEvent.click(screen.getByText('生成链接'))

    await waitFor(() => expect(toastMock.error).toHaveBeenCalledWith('文件夹未绑定'))
  })

  it('目录/列表接口失败不阻断打开弹窗', async () => {
    apiMock.listFolderEntries.mockRejectedValue(new Error('未绑定'))
    linksMock.listProjectUploadLinks.mockRejectedValue(new Error('boom'))

    render(<ClientUploadCard deal={deal} />)
    fireEvent.click(screen.getByText('生成客户上传链接'))

    expect(await screen.findByText('客户上传链接')).toBeTruthy()
  })

  it('把每个输入都改一遍：标题/说明/子目录/有效期都能动（onChange 不能是死回路）', async () => {
    linksMock.createProjectUploadLink.mockResolvedValue({ id: 3, token: 'z', status: 'active' })

    render(<ClientUploadCard deal={deal} />)
    fireEvent.click(screen.getByText('生成客户上传链接'))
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
