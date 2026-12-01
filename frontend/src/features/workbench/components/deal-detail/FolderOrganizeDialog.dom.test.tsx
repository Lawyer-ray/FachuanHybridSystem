// @vitest-environment jsdom
/**
 * AI 整理复核弹窗：两段式的「看方案 → 勾选 → 应用」。
 *
 * 钉住三条与钱/数据安全有关的行为：
 * 1. 模型给的建议**默认勾选仅限「有改动」的行**（原名原目录的行不该被顺手提交）；
 * 2. 应用时提交的是律师**改过之后**的名字与目录，而不是模型原稿；
 * 3. 没勾任何一行时按钮不可用（不发空请求）。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  listFolderEntries: vi.fn(),
}))
const organize = vi.hoisted(() => ({
  planFolderOrganize: vi.fn(),
  applyFolderOrganize: vi.fn(),
}))
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() }))

vi.mock('../../api', () => api)
vi.mock('../../api/folder-organize', () => organize)
vi.mock('sonner', () => ({ toast }))

import { FolderOrganizeDialog } from './FolderOrganizeDialog'

const ITEMS = [
  {
    subpath: '2-客户资料/2026.12.01-微信截图/IMG_0001.pdf',
    name: 'IMG_0001.pdf',
    new_name: '借条 康某 8万.pdf',
    renamed: true,
    move_to: '',
    target_subpath: '2-客户资料/2026.12.01-微信截图',
    summary: '借条',
    confidence: 0.9,
    has_text: true,
  },
  {
    subpath: '2-客户资料/2026.12.01-微信截图/xx.pdf',
    name: 'xx.pdf',
    new_name: 'xx.pdf',
    renamed: false,
    move_to: '',
    target_subpath: '2-客户资料/2026.12.01-微信截图',
    summary: '',
    confidence: 0.4,
    has_text: false,
  },
]

beforeEach(() => {
  api.listFolderEntries.mockReset().mockResolvedValue({ folders: [] })
  organize.planFolderOrganize.mockReset()
  organize.applyFolderOrganize.mockReset()
  Object.values(toast).forEach((fn) => fn.mockReset())
})

function setup() {
  const onClose = vi.fn()
  const onApplied = vi.fn()
  render(<FolderOrganizeDialog contractId={7} onClose={onClose} onApplied={onApplied} />)
  return { onClose, onApplied }
}

describe('FolderOrganizeDialog', () => {
  it('分析后只默认勾选「有改动」的行', async () => {
    organize.planFolderOrganize.mockResolvedValue({ folder: '', items: ITEMS, candidates: [], skipped: 0 })
    setup()
    fireEvent.click(screen.getByRole('button', { name: /开始分析/ }))

    // 建议名在 input 里（不是文本节点）
    expect((await screen.findByLabelText('IMG_0001.pdf 的新名字') as HTMLInputElement).value).toBe('借条 康某 8万.pdf')
    expect(organize.planFolderOrganize).toHaveBeenCalledWith(7, '')
    // 第二行原名原目录：不默认勾
    expect((screen.getByLabelText('选择 xx.pdf') as HTMLInputElement).checked).toBe(false)
    expect((screen.getByLabelText('选择 IMG_0001.pdf') as HTMLInputElement).checked).toBe(true)
  })

  it('应用时提交律师改过的名字，成功后关闭并通知刷新', async () => {
    organize.planFolderOrganize.mockResolvedValue({ folder: '', items: ITEMS, candidates: ['1-合同'], skipped: 0 })
    organize.applyFolderOrganize.mockResolvedValue({ done: [{ subpath: 'a', name: 'b' }], failed: [] })
    const { onClose, onApplied } = setup()

    fireEvent.click(screen.getByRole('button', { name: /开始分析/ }))
    const nameInput = await screen.findByLabelText('IMG_0001.pdf 的新名字')
    fireEvent.change(nameInput, { target: { value: '借条-康某-80000.pdf' } })
    fireEvent.click(screen.getByRole('button', { name: '应用整理' }))

    await waitFor(() =>
      expect(organize.applyFolderOrganize).toHaveBeenCalledWith(
        7,
        [
          {
            subpath: ITEMS[0]!.subpath,
            new_name: '借条-康某-80000.pdf',
            target_subpath: ITEMS[0]!.target_subpath,
          },
        ],
        // 第三个参数是「同时写 .md 旁注」，默认勾选 = true
        true,
      ),
    )
    await waitFor(() => expect(onApplied).toHaveBeenCalled())
    expect(onClose).toHaveBeenCalled()
    expect(toast.success).toHaveBeenCalledWith('已整理 1 份文件')
  })

  it('有失败条目时给警告而不是假装全成功', async () => {
    organize.planFolderOrganize.mockResolvedValue({ folder: '', items: ITEMS, candidates: [], skipped: 0 })
    organize.applyFolderOrganize.mockResolvedValue({
      done: [],
      failed: [{ subpath: ITEMS[0]!.subpath, reason: '同名项目已存在' }],
    })
    setup()

    fireEvent.click(screen.getByRole('button', { name: /开始分析/ }))
    await screen.findByLabelText('IMG_0001.pdf 的新名字')
    fireEvent.click(screen.getByRole('button', { name: '应用整理' }))

    await waitFor(() =>
      expect(toast.warning).toHaveBeenCalledWith('整理完成 0 份，1 份没动', { description: '同名项目已存在' }),
    )
  })

  it('空目录：给一句「没有可整理的文件」，不出表格', async () => {
    organize.planFolderOrganize.mockResolvedValue({ folder: '', items: [], candidates: [], skipped: 0 })
    setup()
    fireEvent.click(screen.getByRole('button', { name: /开始分析/ }))

    await waitFor(() => expect(toast.info).toHaveBeenCalledWith('这个目录里没有可整理的文件'))
    expect(screen.queryByRole('button', { name: '应用整理' })?.hasAttribute('disabled')).toBe(true)
  })
})
