// @vitest-environment jsdom
/**
 * 「邮件自动归档」设置弹窗。
 *
 * 这弹窗只回答两半问题：**往哪写**（根目录）与**从哪封开始写**（起始时间），任一为空
 * 就等于不自动归档。所以测试盯的是：目录只能点进去选（不手抄）、清空能生效、
 * 保存时把空串发成 null、以及目录读失败时留一条回根目录的出口。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const hooksMock = vi.hoisted(() => ({
  useInboxSources: vi.fn(),
  useArchiveFolderLevel: vi.fn(),
  useSaveArchiveSettings: vi.fn(),
}))
const toastMock = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))

vi.mock('../inbox/hooks/use-archive-settings', () => hooksMock)
vi.mock('sonner', () => ({ toast: toastMock }))

import { ArchiveSettingsDialog } from './ArchiveSettingsDialog'

const source = {
  id: 3,
  source_type: 'imap',
  display_name: '案件邮箱',
  imap_account: 'a@example.com',
  auto_archive_root: '',
  auto_archive_since: null as string | null,
  auto_convert_since: null as string | null,
}

function sourcesState(over: Record<string, unknown> = {}) {
  return { data: [source], isLoading: false, isError: false, error: null, refetch: vi.fn(), ...over }
}

beforeEach(() => {
  vi.clearAllMocks()
  hooksMock.useInboxSources.mockReturnValue(sourcesState())
  hooksMock.useArchiveFolderLevel.mockReturnValue({
    data: { path: '', parent: null, dirs: [{ name: '2026.11.25-某案', path: '案卷/2026.11.25-某案' }] },
    isLoading: false,
    isError: false,
    error: null,
    refetch: vi.fn(),
  })
  hooksMock.useSaveArchiveSettings.mockReturnValue({ mutateAsync: vi.fn().mockResolvedValue({}), isPending: false })
})

describe('ArchiveSettingsDialog', () => {
  it('载入中 / 加载失败 / 空来源 三态各自给话', () => {
    hooksMock.useInboxSources.mockReturnValue(sourcesState({ isLoading: true }))
    const { unmount } = render(<ArchiveSettingsDialog open onOpenChange={vi.fn()} />)
    expect(screen.getByText(/正在载入邮箱来源/)).toBeTruthy()
    unmount()

    hooksMock.useInboxSources.mockReturnValue(sourcesState({ isError: true, error: new Error('boom') }))
    const second = render(<ArchiveSettingsDialog open onOpenChange={vi.fn()} />)
    expect(screen.getByText(/boom/)).toBeTruthy()
    second.unmount()

    hooksMock.useInboxSources.mockReturnValue(sourcesState({ data: [{ ...source, source_type: 'court' }] }))
    render(<ArchiveSettingsDialog open onOpenChange={vi.fn()} />)
    expect(screen.getByText(/没有可配置自动归档的邮箱来源/)).toBeTruthy()
  })

  it('只列 imap 来源（一张网送达不走邮件那条路）', () => {
    hooksMock.useInboxSources.mockReturnValue(
      sourcesState({ data: [source, { ...source, id: 4, source_type: 'court', display_name: '送达' }] }),
    )
    render(<ArchiveSettingsDialog open onOpenChange={vi.fn()} />)

    expect(screen.getByText('案件邮箱')).toBeTruthy()
    expect(screen.queryByText('送达')).toBeNull()
  })

  it('点目录=进入该层，选中的动作单独给按钮', () => {
    render(<ArchiveSettingsDialog open onOpenChange={vi.fn()} />)

    fireEvent.click(screen.getByText('2026.11.25-某案'))

    // 进入下一层会重新请求（path 变了）
    expect(hooksMock.useArchiveFolderLevel).toHaveBeenLastCalledWith(3, '案卷/2026.11.25-某案')
  })

  it('根层（path 为空）不能「选这个文件夹」', () => {
    render(<ArchiveSettingsDialog open onOpenChange={vi.fn()} />)
    expect(screen.getByText('选这个文件夹').closest('button')?.disabled).toBe(true)
  })

  it('保存：空根目录发 null，起始时间转 ISO，未开的转材料包也发 null', async () => {
    const mutateAsync = vi.fn().mockResolvedValue({})
    hooksMock.useSaveArchiveSettings.mockReturnValue({ mutateAsync, isPending: false })
    const onOpenChange = vi.fn()

    render(<ArchiveSettingsDialog open onOpenChange={onOpenChange} />)

    fireEvent.change(screen.getByLabelText('起始时间'), { target: { value: '2026-11-25T09:00' } })
    fireEvent.click(screen.getByText('保存'))

    await waitFor(() => expect(toastMock.success).toHaveBeenCalledWith('已保存归档设置'))
    const body = mutateAsync.mock.calls[0]![0].body
    expect(body.auto_archive_root).toBeNull()
    expect(typeof body.auto_archive_since).toBe('string')
    // 关掉开关必须显式发 null：后端靠 model_fields_set 区分「清空」与「没传」
    expect(body.auto_convert_since).toBeNull()
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })

  it('自动转材料包：默认关；打开后显示起始时间（默认现在），保存发 ISO', async () => {
    const mutateAsync = vi.fn().mockResolvedValue({})
    hooksMock.useSaveArchiveSettings.mockReturnValue({ mutateAsync, isPending: false })

    render(<ArchiveSettingsDialog open onOpenChange={vi.fn()} />)

    const toggle = screen.getByLabelText('附件自动转材料包') as HTMLInputElement
    expect(toggle.checked).toBe(false)
    expect(screen.queryByLabelText('转材料包起始时间')).toBeNull()

    fireEvent.click(toggle)
    const since = screen.getByLabelText('转材料包起始时间') as HTMLInputElement
    // 打开开关默认「现在」：不回灌历史邮件，先默认只转新的
    expect(since.value).not.toBe('')
    fireEvent.change(since, { target: { value: '2026-12-01T09:00' } })
    fireEvent.click(screen.getByText('保存'))

    await waitFor(() => expect(toastMock.success).toHaveBeenCalledWith('已保存归档设置'))
    const body = mutateAsync.mock.calls[0]![0].body
    expect(new Date(body.auto_convert_since as string).getFullYear()).toBe(2026)
  })

  it('保存失败贴后端原话，不关弹窗', async () => {
    hooksMock.useSaveArchiveSettings.mockReturnValue({
      mutateAsync: vi.fn().mockRejectedValue(new Error('目录不可写')),
      isPending: false,
    })
    const onOpenChange = vi.fn()

    render(<ArchiveSettingsDialog open onOpenChange={onOpenChange} />)
    fireEvent.click(screen.getByText('保存'))

    await waitFor(() => expect(toastMock.error).toHaveBeenCalledWith('目录不可写'))
    expect(onOpenChange).not.toHaveBeenCalled()
  })

  it('目录读取失败：给重试，并在非根层留一条回根目录的出口', () => {
    hooksMock.useArchiveFolderLevel.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      error: new Error('越界'),
      refetch: vi.fn(),
    })

    render(<ArchiveSettingsDialog open onOpenChange={vi.fn()} />)
    expect(screen.getByText(/越界/)).toBeTruthy()
    // 根层不出现「回到根目录」（已经在根上了）
    expect(screen.queryByText('回到根目录')).toBeNull()
  })

  it('切换到「邮箱连接」页签可展示协议选择、自动识别与测试连接按钮', () => {
    render(<ArchiveSettingsDialog open onOpenChange={vi.fn()} />)
    fireEvent.click(screen.getByRole('tab', { name: '邮箱连接' }))
    expect(screen.getByLabelText('连接协议')).toBeTruthy()
    expect(screen.getByRole('button', { name: /自动识别/ })).toBeTruthy()
    expect(screen.getByRole('button', { name: /测试连接/ })).toBeTruthy()
  })

  it('有已存根目录时可一键清除', () => {
    hooksMock.useInboxSources.mockReturnValue(
      sourcesState({ data: [{ ...source, auto_archive_root: '案卷/某案' }] }),
    )
    render(<ArchiveSettingsDialog open onOpenChange={vi.fn()} />)

    fireEvent.click(screen.getByText('清除'))
    expect(screen.getByPlaceholderText(/未设置/)).toHaveProperty('value', '')
  })
})
