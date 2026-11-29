// @vitest-environment jsdom
/**
 * Finder 式目录选择器：逐层展开 / 点行选中 / 上一级。
 *
 * 这里钉住的是**交互口径**而不是样式：
 * - 点行 = 选中（要绑的就是它），并顺手展开看下一层；
 * - 点三角 = 只展开/收起，**不改选中**（想先看一眼再决定时不该反复改选中）；
 * - 「上一级」= 去父目录**并选中父目录**（否则上一级之后当前层永远选不了）；
 * - 换根进行中（`navigating`）时不可再点，避免连点把视图来回切。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({ browseContractFolders: vi.fn() }))
vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  ...api,
}))

import { FolderBrowseTree } from './FolderBrowseTree'

const ROOT = '/Users/x/Downloads'
const A = ROOT + '/A'
const A1 = A + '/A-1'

const LEVELS: Record<string, { name: string; path: string }[]> = {
  [ROOT]: [{ name: 'A', path: A }],
  [A]: [{ name: 'A-1', path: A1 }],
  [A1]: [],
}

function wrap(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}

beforeEach(() => {
  vi.clearAllMocks()
  api.browseContractFolders.mockImplementation(async (path: string | null) => ({
    browsable: true,
    message: null,
    path: path ?? ROOT,
    parent_path: path === ROOT ? '/Users/x' : null,
    entries: LEVELS[path ?? ROOT] ?? [],
    storage_type: 'local',
  }))
})

describe('FolderBrowseTree', () => {
  it('点行 = 选中 + 展开下一层（懒加载，只请求被展开的那一层）', async () => {
    const onSelect = vi.fn()
    wrap(<FolderBrowseTree rootPath={ROOT} selectedPath="" onSelect={onSelect} onNavigateUp={vi.fn()} />)

    fireEvent.click(await screen.findByRole('treeitem', { name: /A/ }))
    expect(onSelect).toHaveBeenCalledWith(A)
    expect(await screen.findByText('A-1')).toBeTruthy()
    expect(api.browseContractFolders).toHaveBeenCalledWith(A)
  })

  it('点三角只切换展开，不改选中', async () => {
    const onSelect = vi.fn()
    wrap(<FolderBrowseTree rootPath={ROOT} selectedPath="" onSelect={onSelect} onNavigateUp={vi.fn()} />)

    fireEvent.click(await screen.findByRole('button', { name: '展开 A' }))
    expect(onSelect).not.toHaveBeenCalled()
    expect(await screen.findByRole('button', { name: '收起 A' })).toBeTruthy()
    expect(await screen.findByText('A-1')).toBeTruthy()
  })

  it('「上一级」带上父目录，由调用方决定怎么处理', async () => {
    const onNavigateUp = vi.fn()
    wrap(<FolderBrowseTree rootPath={ROOT} selectedPath="" onSelect={vi.fn()} onNavigateUp={onNavigateUp} />)

    fireEvent.click(await screen.findByRole('button', { name: /上一级/ }))
    expect(onNavigateUp).toHaveBeenCalledWith('/Users/x')
  })

  it('换根进行中（navigating）：「上一级」不可再点', async () => {
    const onNavigateUp = vi.fn()
    wrap(
      <FolderBrowseTree
        rootPath={ROOT}
        selectedPath=""
        onSelect={vi.fn()}
        onNavigateUp={onNavigateUp}
        navigating
      />,
    )

    const up = (await screen.findByRole('button', { name: /上一级/ })) as HTMLButtonElement
    expect(up.disabled).toBe(true)
    expect(up.getAttribute('aria-busy')).toBe('true')
    fireEvent.click(up)
    expect(onNavigateUp).not.toHaveBeenCalled()
  })

  it('不可浏览：说清原因，不假装是空目录', async () => {
    api.browseContractFolders.mockResolvedValueOnce({
      browsable: false,
      message: '目标路径不在允许范围内',
      path: ROOT,
      parent_path: null,
      entries: [],
      storage_type: 'local',
    })
    wrap(<FolderBrowseTree rootPath={ROOT} selectedPath="" onSelect={vi.fn()} onNavigateUp={vi.fn()} />)

    expect(await screen.findByText('目标路径不在允许范围内')).toBeTruthy()
    expect(screen.queryByText('（没有子文件夹）')).toBeNull()
  })

  it('读取失败：给原错误 + 重试入口（一次临时失败不等于这台机器没目录）', async () => {
    api.browseContractFolders.mockRejectedValueOnce(new Error('目录读取失败'))
    wrap(<FolderBrowseTree rootPath={ROOT} selectedPath="" onSelect={vi.fn()} onNavigateUp={vi.fn()} />)

    expect(await screen.findByText(/目录读取失败/)).toBeTruthy()
    expect(screen.getByRole('button', { name: '重试' })).toBeTruthy()
    await waitFor(() => expect(api.browseContractFolders).toHaveBeenCalledTimes(1))
  })
})
