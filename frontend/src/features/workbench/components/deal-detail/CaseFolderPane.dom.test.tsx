// @vitest-environment jsdom
/**
 * CaseFolderPane 测试（jsdom）：未绑定态只剩一个主按钮 + 生成文件夹是文字链；
 * 已绑定态的节头动作与右栏同一套（「新建」aria-label = 新建文件夹、「改绑」读屏名 = 改绑定）。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  generateCaseFolder: vi.fn(),
  listFolderEntries: vi.fn(),
}))
vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  ...api,
}))
vi.mock('../../hooks/use-workbench-data', () => ({
  workbenchKeys: {
    folderEntries: (k: string, id: number) => ['folders', k, id],
    folderEntriesItem: (k: string, id: number, sp: string) => ['folders', k, id, sp],
  },
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))
// 绑定弹窗自身有独立测试；这里只确认「改绑定」真的把它打开
vi.mock('./FolderBindDialog', () => ({
  FolderBindDialog: ({ kind }: { kind: 'case' | 'contract' }) => (
    <div>改绑{kind === 'case' ? '案件' : '合同'}文件夹</div>
  ),
}))

import { CaseFolderPane } from './CaseFolderPane'

function wrap(ui: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}

beforeEach(() => {
  vi.clearAllMocks()
  api.listFolderEntries.mockResolvedValue({
    browsable: true,
    message: null,
    path_display: '/x',
    subpath: '',
    parent_subpath: '',
    folders: [],
    files: [],
  })
})

describe('CaseFolderPane：未绑定态', () => {
  it('只有一枚全宽主按钮（绑定文件夹）；生成文件夹降为行内文字链', () => {
    wrap(<CaseFolderPane caseId={1} binding={null} />)

    expect(screen.getByText(/这个案件还没绑定文件夹/)).toBeTruthy()
    const bind = screen.getByRole('button', { name: /绑定文件夹/ })
    expect(bind.className).toContain('w-full')

    // 生成文件夹仍在（落盘到合同文件夹，未绑案件也能先生成），但不再是第二个全宽按钮
    const gen = screen.getByRole('button', { name: /生成文件夹/ })
    expect(gen.className).not.toContain('w-full')
    expect(gen.className).toContain('underline')

    const fullWidth = Array.from(document.querySelectorAll('button')).filter((b) =>
      b.className.includes('w-full'),
    )
    expect(fullWidth).toHaveLength(1)
  })
})

describe('CaseFolderPane：已绑定态节头动作', () => {
  const BINDING = {
    id: 1,
    case_id: 1,
    folder_path: '/x',
    folder_path_display: '/x',
    storage_type: 'local',
    is_accessible: true,
  }

  it('「新建」的读屏名是「新建文件夹」；「改绑」与右栏同名（改绑定）', async () => {
    wrap(<CaseFolderPane caseId={1} binding={BINDING} />)
    await waitFor(() => expect(screen.getByText('案件文件夹')).toBeTruthy())

    const newBtn = screen.getByRole('button', { name: '新建文件夹' })
    // 可见文字仍是「新建」，完整名字在 sr-only 里（读屏读「新建文件夹」）
    expect(within(newBtn).getByText('新建')).toBeTruthy()
    expect(screen.getByRole('button', { name: '改绑定' })).toBeTruthy()
    expect(screen.getByRole('button', { name: /生成文件夹/ })).toBeTruthy()
  })

  it('点「改绑定」打开绑定弹窗（从当前绑定那一层展开）', async () => {
    wrap(<CaseFolderPane caseId={1} binding={BINDING} />)
    await waitFor(() => expect(screen.getByText('案件文件夹')).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: '改绑定' }))
    expect(await screen.findByText('改绑案件文件夹')).toBeTruthy()
  })

  it('折叠目录显示子项数：案件端点带 file_count 时不用展开就能看到', async () => {
    api.listFolderEntries.mockResolvedValue({
      browsable: true,
      message: null,
      path_display: '/x',
      subpath: '',
      parent_subpath: '',
      folders: [{ name: '1-起诉材料', subpath: '1-起诉材料', file_count: 2 }],
      files: [],
    })
    wrap(<CaseFolderPane caseId={1} binding={BINDING} />)
    await waitFor(() => expect(screen.getByText('1-起诉材料')).toBeTruthy())

    const row = screen.getByText('1-起诉材料').closest('[role="treeitem"]') as HTMLElement
    expect(row.getAttribute('aria-expanded')).toBe('false')
    expect(within(row).getByText('2 项')).toBeTruthy()
  })
})
