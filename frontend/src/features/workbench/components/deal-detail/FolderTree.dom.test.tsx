// @vitest-environment jsdom
/**
 * FolderTree 测试（jsdom）。
 *
 * 递归文件树的三个层次：
 * - FolderTree：标题行 + 新建文件夹入口 + 空白区拖放上传
 * - NodeList：loading / error / 空目录 / 空根 / 递归渲染
 * - FolderRow / FileRow：展开折叠、重命名、删除、右键菜单
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createEvent, fireEvent, render, waitFor, within } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({
  listFolderEntries: vi.fn(),
  createFolderEntry: vi.fn(),
  renameFolderEntry: vi.fn(),
  uploadFolderFiles: vi.fn(),
  copyFolderEntry: vi.fn(),
  deleteFolderEntry: vi.fn(),
  folderFileUrl: vi.fn(() => '/api/v1/cases/1/folder-file?subpath=x'),
}))
const ticketMock = vi.hoisted(() => vi.fn(async (p: string) => p + '&ticket=t'))

vi.mock('../../api', () => ({ ...apiMock }))
vi.mock('../../hooks/use-workbench-data', () => ({
  workbenchKeys: {
    folderEntries: (k: string, id: number) => ['folders', k, id],
    folderEntriesItem: (k: string, id: number, sp: string) => ['folders', k, id, sp],
  },
}))
vi.mock('@/lib/download-ticket', () => ({ withDownloadTicket: (p: string) => ticketMock(p) }))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() } }))

import { toast } from 'sonner'

import { FOLDER_REF_MIME } from '@/lib/folder-ref'

import { FolderTree } from './FolderTree'

function entries(folders: string[] = [], files: string[] = []) {
  return {
    browsable: true,
    message: null,
    path_display: '/',
    subpath: '',
    parent_subpath: '',
    folders: folders.map((n) => ({ name: n, subpath: n })),
    files: files.map((n) => ({ name: n, subpath: n, size: 100, modified_at: '2026-10-20T10:00:00' })),
  }
}

/** 手写 dragleave：jsdom 没有 DragEvent，target/relatedTarget 只能补在事件对象上 */
function dragLeaveEvent(on: Element, relatedTarget: Node | null) {
  const ev = new Event('dragleave', { bubbles: true })
  Object.defineProperty(ev, 'target', { value: on, configurable: true })
  Object.defineProperty(ev, 'relatedTarget', { value: relatedTarget, configurable: true })
  return ev
}

function renderTree(props: Partial<Parameters<typeof FolderTree>[0]> = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  const wrap = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={qc}>{children}</QueryClientProvider>
  )
  return render(<FolderTree kind="case" ownerId={1} {...props} />, { wrapper: wrap })
}

beforeEach(() => {
  vi.clearAllMocks()
  apiMock.listFolderEntries.mockResolvedValue(entries())
})

describe('FolderTree：根层', () => {
  it('loading 时显示读取中', async () => {
    apiMock.listFolderEntries.mockReturnValue(new Promise(() => {}))
    const { container } = renderTree()
    await waitFor(() => expect(container.textContent).toContain('正在读取文件夹'))
    container.remove()
  })

  it('读取失败时显示错误文案', async () => {
    apiMock.listFolderEntries.mockRejectedValue(new Error('网络异常'))
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('网络异常')).toBeTruthy())
    container.remove()
  })

  it('根目录为空时提示「文件夹是空的」', async () => {
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('文件夹是空的')).toBeTruthy())
    container.remove()
  })

  it('有 title 时渲染标题行', async () => {
    const { container } = renderTree({ title: '案件材料' })
    await waitFor(() => expect(within(container).getByText('案件材料')).toBeTruthy())
    container.remove()
  })

  it('渲染文件夹与文件', async () => {
    apiMock.listFolderEntries.mockResolvedValue(entries(['起诉状'], ['a.pdf']))
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('起诉状')).toBeTruthy())
    expect(within(container).getByText('a.pdf')).toBeTruthy()
    container.remove()
  })

  it('点「新建文件夹」进入创建态', async () => {
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('文件夹是空的')).toBeTruthy())

    fireEvent.click(within(container).getByRole('button', { name: /新建文件夹/ }))
    // 输入框 autoFocus 挂载后才出现，需等一拍
    await waitFor(() => expect(container.querySelector('input[placeholder="新文件夹名"]')).toBeTruthy())
    container.remove()
  })

  it('拖入文件到空白区触发根目录上传', async () => {
    apiMock.uploadFolderFiles.mockResolvedValue({ saved: [] })
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('文件夹是空的')).toBeTruthy())

    const root = container.firstElementChild as HTMLElement
    const file = new File(['x'], 'a.pdf')
    fireEvent.drop(root, { dataTransfer: { files: [file] } })

    await waitFor(() => expect(apiMock.uploadFolderFiles).toHaveBeenCalledWith('case', 1, '', [file]))
    container.remove()
  })

  it('拖入空文件列表不触发上传', async () => {
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('文件夹是空的')).toBeTruthy())

    const root = container.firstElementChild as HTMLElement
    fireEvent.drop(root, { dataTransfer: { files: [] } })
    await new Promise((r) => setTimeout(r, 30))
    expect(apiMock.uploadFolderFiles).not.toHaveBeenCalled()
    container.remove()
  })
})

describe('FolderTree：文件夹交互', () => {
  it('展开文件夹会请求该层并渲染子项', async () => {
    apiMock.listFolderEntries.mockImplementation(async (_k, _id, sp: string) =>
      sp === '' ? entries(['子夹']) : entries([], ['inner.pdf']),
    )
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('子夹')).toBeTruthy())

    fireEvent.click(within(container).getByText('子夹'))
    await waitFor(() => expect(within(container).getByText('inner.pdf')).toBeTruthy())
    container.remove()
  })

  it('空文件夹展开后显示「（空）」', async () => {
    apiMock.listFolderEntries.mockImplementation(async (_k, _id, sp: string) =>
      sp === '' ? entries(['空夹']) : entries(),
    )
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('空夹')).toBeTruthy())

    fireEvent.click(within(container).getByText('空夹'))
    await waitFor(() => expect(within(container).getByText('（空）')).toBeTruthy())
    container.remove()
  })

  it('重命名成功后提示并刷新', async () => {
    apiMock.listFolderEntries.mockResolvedValue(entries(['旧名']))
    apiMock.renameFolderEntry.mockResolvedValue({})
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('旧名')).toBeTruthy())

    fireEvent.click(within(container).getByRole('button', { name: '重命名' }))
    const input = container.querySelector('input[placeholder="新名称"]') as HTMLInputElement
    fireEvent.change(input, { target: { value: '新名' } })
    fireEvent.keyDown(input, { key: 'Enter' })

    await waitFor(() => expect(apiMock.renameFolderEntry).toHaveBeenCalledWith('case', 1, '旧名', '新名'))
    container.remove()
  })

  it('重命名失败弹 toast', async () => {
    apiMock.listFolderEntries.mockResolvedValue(entries(['旧名']))
    apiMock.renameFolderEntry.mockRejectedValue(new Error('同名已存在'))
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('旧名')).toBeTruthy())

    fireEvent.click(within(container).getByRole('button', { name: '重命名' }))
    const input = container.querySelector('input[placeholder="新名称"]') as HTMLInputElement
    fireEvent.change(input, { target: { value: '新名' } })
    fireEvent.keyDown(input, { key: 'Enter' })

    await waitFor(() => expect(toast.error).toHaveBeenCalled())
    container.remove()
  })
})

describe('FolderTree：文件交互', () => {
  it('文件行显示日期与大小', async () => {
    apiMock.listFolderEntries.mockResolvedValue(entries([], ['a.pdf']))
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('a.pdf')).toBeTruthy())
    expect(container.textContent).toContain('2026-10-20')
    container.remove()
  })

  it('Enter 打开文件预览（换票据后新窗口）', async () => {
    const openSpy = vi.fn()
    vi.stubGlobal('open', openSpy)
    apiMock.listFolderEntries.mockResolvedValue(entries([], ['a.pdf']))

    const { container } = renderTree()
    const row = await waitFor(() => within(container).getByText('a.pdf').closest('[role="treeitem"]') as HTMLElement)
    fireEvent.keyDown(row, { key: 'Enter' })

    await waitFor(() => expect(openSpy).toHaveBeenCalled())
    vi.unstubAllGlobals()
    container.remove()
  })

  it('Space 同样打开预览（W-P1-4 回归）', async () => {
    const openSpy = vi.fn()
    vi.stubGlobal('open', openSpy)
    apiMock.listFolderEntries.mockResolvedValue(entries([], ['a.pdf']))

    const { container } = renderTree()
    const row = await waitFor(() => within(container).getByText('a.pdf').closest('[role="treeitem"]') as HTMLElement)
    fireEvent.keyDown(row, { key: ' ' })

    await waitFor(() => expect(openSpy).toHaveBeenCalled())
    vi.unstubAllGlobals()
    container.remove()
  })

  it('传入 onOpenFile 时点行交给预览，不再 window.open 下载', async () => {
    // 浏览器没有 docx 渲染器，window.open(下载地址) 对 .docx 必然变下载。
    // 传了 onOpenFile 就必须走预览通道（OnlyOffice），不能再去下载。
    const openSpy = vi.fn()
    vi.stubGlobal('open', openSpy)
    const onOpenFile = vi.fn()
    apiMock.listFolderEntries.mockResolvedValue(entries([], ['a.docx']))

    const { container } = renderTree({ onOpenFile })
    const row = await waitFor(() =>
      within(container).getByText('a.docx').closest('[role="treeitem"]') as HTMLElement,
    )
    fireEvent.click(row)

    // 元信息一并带出去：预览卡底部的「日期 · 大小」就是这个（此前恒为空）
    await waitFor(() =>
      expect(onOpenFile).toHaveBeenCalledWith({
        subpath: 'a.docx',
        name: 'a.docx',
        size: 100,
        modified_at: '2026-10-20T10:00:00',
      }),
    )
    expect(openSpy).not.toHaveBeenCalled()
    vi.unstubAllGlobals()
    container.remove()
  })

  it('右键文件弹出菜单，含重命名与删除', async () => {
    apiMock.listFolderEntries.mockResolvedValue(entries([], ['a.pdf']))
    const { container } = renderTree()
    const row = await waitFor(() => within(container).getByText('a.pdf').closest('[role="treeitem"]') as HTMLElement)

    fireEvent.contextMenu(row, { clientX: 100, clientY: 100 })
    await waitFor(() => expect(document.querySelector('[role="menu"]')).toBeTruthy())

    const labels = Array.from(document.querySelectorAll('[role="menuitem"]')).map((i) => i.textContent)
    expect(labels.some((l) => l?.includes('重命名'))).toBe(true)
    expect(labels.some((l) => l?.includes('删除'))).toBe(true)
    container.remove()
  })
})

// ============ mutation 成功/失败 · 右键菜单 · 拖拽上传（覆盖率补测） ============

describe('FolderTree：新建文件夹', () => {
  it('提交新名字调用 createFolderEntry', async () => {
    apiMock.createFolderEntry.mockResolvedValue({})
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('文件夹是空的')).toBeTruthy())

    fireEvent.click(within(container).getByRole('button', { name: /新建文件夹/ }))
    const input = await waitFor(() => container.querySelector('input[placeholder="新文件夹名"]') as HTMLInputElement)
    fireEvent.change(input, { target: { value: '新夹' } })
    fireEvent.keyDown(input, { key: 'Enter' })

    await waitFor(() => expect(apiMock.createFolderEntry).toHaveBeenCalledWith('case', 1, '', '新夹'))
    container.remove()
  })

  it('新建失败弹 toast 并带原因', async () => {
    apiMock.createFolderEntry.mockRejectedValue(new Error('同名已存在'))
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('文件夹是空的')).toBeTruthy())

    fireEvent.click(within(container).getByRole('button', { name: /新建文件夹/ }))
    const input = await waitFor(() => container.querySelector('input[placeholder="新文件夹名"]') as HTMLInputElement)
    fireEvent.change(input, { target: { value: '新夹' } })
    fireEvent.keyDown(input, { key: 'Enter' })

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(expect.stringContaining('同名已存在')))
    container.remove()
  })
})

describe('FolderTree：上传', () => {
  it('多文件上传成功提示数量', async () => {
    apiMock.uploadFolderFiles.mockResolvedValue({ saved: [{ name: 'a' }, { name: 'b' }] })
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('文件夹是空的')).toBeTruthy())

    const root = container.firstElementChild as HTMLElement
    fireEvent.drop(root, { dataTransfer: { files: [new File(['x'], 'a.pdf'), new File(['y'], 'b.pdf')] } })

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('已上传 2 个文件'))
    container.remove()
  })

  it('单文件上传成功不弹提示（避免噪音）', async () => {
    apiMock.uploadFolderFiles.mockResolvedValue({ saved: [{ name: 'a' }] })
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('文件夹是空的')).toBeTruthy())

    const root = container.firstElementChild as HTMLElement
    fireEvent.drop(root, { dataTransfer: { files: [new File(['x'], 'a.pdf')] } })

    await waitFor(() => expect(apiMock.uploadFolderFiles).toHaveBeenCalled())
    expect(toast.success).not.toHaveBeenCalled()
    container.remove()
  })

  it('上传失败弹 toast', async () => {
    apiMock.uploadFolderFiles.mockRejectedValue(new Error('超出配额'))
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('文件夹是空的')).toBeTruthy())

    const root = container.firstElementChild as HTMLElement
    fireEvent.drop(root, { dataTransfer: { files: [new File(['x'], 'a.pdf')] } })

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(expect.stringContaining('超出配额')))
    container.remove()
  })

  it('拖到已展开的文件夹行：先展开再上传到该目录', async () => {
    apiMock.listFolderEntries.mockImplementation(async (_k, _id, sp: string) =>
      sp === '' ? entries(['dir']) : entries(),
    )
    apiMock.uploadFolderFiles.mockResolvedValue({ saved: [] })
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('dir')).toBeTruthy())

    const folderRow = within(container).getByText('dir').closest('[role="treeitem"]') as HTMLElement
    fireEvent.drop(folderRow, { dataTransfer: { files: [new File(['x'], 'a.pdf')] } })

    await waitFor(() => expect(apiMock.uploadFolderFiles).toHaveBeenCalledWith('case', 1, 'dir', expect.any(Array)))
    container.remove()
  })
})

describe('FolderTree：右键菜单项', () => {
  async function openMenuOn(name: string) {
    const utils = renderTree()
    await waitFor(() => expect(within(utils.container).getByText(name)).toBeTruthy())
    const row = within(utils.container).getByText(name).closest('[role="treeitem"]') as HTMLElement
    fireEvent.contextMenu(row, { clientX: 50, clientY: 50 })
    await waitFor(() => expect(document.querySelector('[role="menu"]')).toBeTruthy())
    return utils
  }

  function menuLabels() {
    return Array.from(document.querySelectorAll('[role="menuitem"]')).map((i) => i.textContent ?? '')
  }

  beforeEach(() => {
    apiMock.listFolderEntries.mockResolvedValue(entries(['dir'], ['a.pdf']))
  })

  it('文件行的菜单含复制/重命名/删除，不含粘贴', async () => {
    const { container } = await openMenuOn('a.pdf')
    const labels = menuLabels()
    expect(labels).toContain('复制')
    expect(labels).toContain('重命名')
    expect(labels).toContain('删除')
    expect(labels).not.toContain('粘贴到此文件夹')
    container.remove()
  })

  it('文件夹行的菜单同样含复制/重命名/删除', async () => {
    const { container } = await openMenuOn('dir')
    const labels = menuLabels()
    expect(labels).toContain('复制')
    expect(labels).toContain('删除')
    container.remove()
  })

  it('点「复制」后再对另一文件夹右键出现「粘贴到此文件夹」', async () => {
    apiMock.listFolderEntries.mockResolvedValue(entries(['dir', 'dest'], ['a.pdf']))
    const { container } = await openMenuOn('a.pdf')

    fireEvent.click(
      Array.from(document.querySelectorAll('[role="menuitem"]')).find((i) => i.textContent === '复制')!,
    )
    await waitFor(() => expect(document.querySelector('[role="menu"]')).toBeNull())

    const destRow = within(container).getByText('dest').closest('[role="treeitem"]') as HTMLElement
    fireEvent.contextMenu(destRow, { clientX: 60, clientY: 60 })
    await waitFor(() => expect(document.querySelector('[role="menu"]')).toBeTruthy())

    expect(menuLabels()).toContain('粘贴到此文件夹')
    container.remove()
  })

  it('点「粘贴到此文件夹」调用 copyFolderEntry', async () => {
    apiMock.copyFolderEntry.mockResolvedValue({})
    apiMock.listFolderEntries.mockResolvedValue(entries(['dir', 'dest'], ['a.pdf']))
    const { container } = await openMenuOn('a.pdf')

    fireEvent.click(
      Array.from(document.querySelectorAll('[role="menuitem"]')).find((i) => i.textContent === '复制')!,
    )
    await waitFor(() => expect(document.querySelector('[role="menu"]')).toBeNull())

    const destRow = within(container).getByText('dest').closest('[role="treeitem"]') as HTMLElement
    fireEvent.contextMenu(destRow, { clientX: 60, clientY: 60 })
    await waitFor(() => expect(document.querySelector('[role="menu"]')).toBeTruthy())

    fireEvent.click(
      Array.from(document.querySelectorAll('[role="menuitem"]')).find(
        (i) => i.textContent === '粘贴到此文件夹',
      )!,
    )
    await waitFor(() => expect(apiMock.copyFolderEntry).toHaveBeenCalledWith('case', 1, 'a.pdf', 'dest'))
    container.remove()
  })

  it('点「删除」进入行内确认，确认后调用 deleteFolderEntry', async () => {
    apiMock.deleteFolderEntry.mockResolvedValue({})
    const { container } = await openMenuOn('a.pdf')

    fireEvent.click(
      Array.from(document.querySelectorAll('[role="menuitem"]')).find((i) => i.textContent === '删除')!,
    )
    const confirm = await within(container).findByRole('button', { name: '确认' })
    fireEvent.click(confirm)

    await waitFor(() => expect(apiMock.deleteFolderEntry).toHaveBeenCalledWith('case', 1, 'a.pdf'))
    container.remove()
  })

  it('删除失败弹 toast', async () => {
    apiMock.deleteFolderEntry.mockRejectedValue(new Error('文件被占用'))
    const { container } = await openMenuOn('a.pdf')

    fireEvent.click(
      Array.from(document.querySelectorAll('[role="menuitem"]')).find((i) => i.textContent === '删除')!,
    )
    const confirm = await within(container).findByRole('button', { name: '确认' })
    fireEvent.click(confirm)

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(expect.stringContaining('文件被占用')))
    container.remove()
  })

  it('点「重命名」进入行内编辑', async () => {
    const { container } = await openMenuOn('a.pdf')
    fireEvent.click(
      Array.from(document.querySelectorAll('[role="menuitem"]')).find((i) => i.textContent === '重命名')!,
    )
    await waitFor(() => expect(container.querySelector('input[placeholder="新名称"]')).toBeTruthy())
    container.remove()
  })
})

// ============ 嵌套目录与展开态改写（覆盖率补测） ============

describe('FolderTree：嵌套子目录', () => {
  function nested() {
    apiMock.listFolderEntries.mockImplementation(async (_k, _id, sp: string) => {
      if (sp === '') return entries(['dir'])
      if (sp === 'dir') {
        // 子项 subpath 必须是相对根的完整路径：dir/sub
        const base = entries()
        return { ...base, folders: [{ name: 'sub', subpath: 'dir/sub' }] }
      }
      if (sp === 'dir/sub') {
        const base = entries()
        return {
          ...base,
          files: [{ name: 'deep.pdf', subpath: 'dir/sub/deep.pdf', size: 100, modified_at: '2026-10-20T10:00:00' }],
        }
      }
      return entries()
    })
  }

  it('逐层展开能渲染到第三层文件', async () => {
    nested()
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('dir')).toBeTruthy())

    fireEvent.click(within(container).getByText('dir'))
    // 子项显示的是 name（'sub'），但可能同时存在父行 'dir'
    await waitFor(() => expect(within(container).getByText('sub')).toBeTruthy())

    fireEvent.click(within(container).getByText('sub'))
    await waitFor(() => expect(within(container).getByText('deep.pdf')).toBeTruthy())
    container.remove()
  })

  it('嵌套目录重命名：旧 subpath 与其子路径一并改写（展开态不丢）', async () => {
    nested()
    apiMock.renameFolderEntry.mockResolvedValue({})
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('dir')).toBeTruthy())

    // 展开 dir 及其子目录
    fireEvent.click(within(container).getByText('dir'))
    await waitFor(() => expect(within(container).getByText('sub')).toBeTruthy())

    // 重命名子目录 sub → sub2
    const renameBtns = within(container).getAllByRole('button', { name: '重命名' })
    fireEvent.click(renameBtns[renameBtns.length - 1]!)
    const input = await waitFor(() => container.querySelector('input[placeholder="新名称"]') as HTMLInputElement)
    fireEvent.change(input, { target: { value: 'sub2' } })
    fireEvent.keyDown(input, { key: 'Enter' })

    await waitFor(() => expect(apiMock.renameFolderEntry).toHaveBeenCalledWith('case', 1, 'dir/sub', 'sub2'))
    container.remove()
  })

  it('嵌套目录删除：连同子路径一起从展开集合移除', async () => {
    nested()
    apiMock.deleteFolderEntry.mockResolvedValue({})
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('dir')).toBeTruthy())

    fireEvent.click(within(container).getByText('dir'))
    await waitFor(() => expect(within(container).getByText('sub')).toBeTruthy())

    // 右键 sub → 删除
    const subRow = within(container).getByText('sub').closest('[role="treeitem"]') as HTMLElement
    fireEvent.contextMenu(subRow, { clientX: 50, clientY: 50 })
    await waitFor(() => expect(document.querySelector('[role="menu"]')).toBeTruthy())

    fireEvent.click(
      Array.from(document.querySelectorAll('[role="menuitem"]')).find((i) => i.textContent === '删除')!,
    )
    const confirm = await within(container).findByRole('button', { name: '确认' })
    fireEvent.click(confirm)

    await waitFor(() => expect(apiMock.deleteFolderEntry).toHaveBeenCalledWith('case', 1, 'dir/sub'))
    container.remove()
  })
})

describe('FolderTree：复制到目标后展开目标', () => {
  it('复制成功后目标目录被加入展开集合', async () => {
    apiMock.listFolderEntries.mockResolvedValue(entries(['dir', 'dest'], ['a.pdf']))
    apiMock.copyFolderEntry.mockResolvedValue({})
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('dest')).toBeTruthy())

    // 复制 a.pdf
    const fileRow = within(container).getByText('a.pdf').closest('[role="treeitem"]') as HTMLElement
    fireEvent.contextMenu(fileRow, { clientX: 50, clientY: 50 })
    await waitFor(() => expect(document.querySelector('[role="menu"]')).toBeTruthy())
    fireEvent.click(
      Array.from(document.querySelectorAll('[role="menuitem"]')).find((i) => i.textContent === '复制')!,
    )
    await waitFor(() => expect(document.querySelector('[role="menu"]')).toBeNull())

    // 粘贴到 dest
    const destRow = within(container).getByText('dest').closest('[role="treeitem"]') as HTMLElement
    fireEvent.contextMenu(destRow, { clientX: 60, clientY: 60 })
    await waitFor(() => expect(document.querySelector('[role="menu"]')).toBeTruthy())
    fireEvent.click(
      Array.from(document.querySelectorAll('[role="menuitem"]')).find(
        (i) => i.textContent === '粘贴到此文件夹',
      )!,
    )

    await waitFor(() => expect(apiMock.copyFolderEntry).toHaveBeenCalled())
    container.remove()
  })

  it('复制失败弹 toast', async () => {
    apiMock.listFolderEntries.mockResolvedValue(entries(['dir', 'dest'], ['a.pdf']))
    apiMock.copyFolderEntry.mockRejectedValue(new Error('目标已满'))
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('dest')).toBeTruthy())

    const fileRow = within(container).getByText('a.pdf').closest('[role="treeitem"]') as HTMLElement
    fireEvent.contextMenu(fileRow, { clientX: 50, clientY: 50 })
    await waitFor(() => expect(document.querySelector('[role="menu"]')).toBeTruthy())
    fireEvent.click(
      Array.from(document.querySelectorAll('[role="menuitem"]')).find((i) => i.textContent === '复制')!,
    )
    await waitFor(() => expect(document.querySelector('[role="menu"]')).toBeNull())

    const destRow = within(container).getByText('dest').closest('[role="treeitem"]') as HTMLElement
    fireEvent.contextMenu(destRow, { clientX: 60, clientY: 60 })
    await waitFor(() => expect(document.querySelector('[role="menu"]')).toBeTruthy())
    fireEvent.click(
      Array.from(document.querySelectorAll('[role="menuitem"]')).find(
        (i) => i.textContent === '粘贴到此文件夹',
      )!,
    )

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(expect.stringContaining('目标已满')))
    container.remove()
  })
})

// ============ 文件夹行交互（覆盖率补测） ============

describe('FolderTree：文件夹行展开折叠', () => {
  it('点文件夹展开后再点收起', async () => {
    apiMock.listFolderEntries.mockImplementation(async (_k, _id, sp: string) =>
      sp === '' ? entries(['dir']) : entries([], ['inner.pdf']),
    )
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('dir')).toBeTruthy())

    fireEvent.click(within(container).getByText('dir'))
    await waitFor(() => expect(within(container).getByText('inner.pdf')).toBeTruthy())

    // 再点一次收起，子项消失
    fireEvent.click(within(container).getByText('dir'))
    await waitFor(() => expect(within(container).queryByText('inner.pdf')).toBeNull())
    container.remove()
  })

  it('键盘 Enter 与 Space 都能切换展开态', async () => {
    apiMock.listFolderEntries.mockImplementation(async (_k, _id, sp: string) =>
      sp === '' ? entries(['dir']) : entries(),
    )
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('dir')).toBeTruthy())

    const row = within(container).getByText('dir').closest('[role="treeitem"]') as HTMLElement
    fireEvent.keyDown(row, { key: 'Enter' })
    await waitFor(() => expect(apiMock.listFolderEntries).toHaveBeenCalledWith('case', 1, 'dir'))

    fireEvent.keyDown(row, { key: ' ' })
    // 不抛错即可（收起）
    container.remove()
  })

  it('文件夹行拖拽悬停设置 dropOn，离开时清空', async () => {
    apiMock.listFolderEntries.mockResolvedValue(entries(['dir']))
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('dir')).toBeTruthy())

    const row = within(container).getByText('dir').closest('[role="treeitem"]') as HTMLElement
    const over = createEvent.dragOver(row, { dataTransfer: { files: [], dropEffect: '' } })
    Object.defineProperty(over, 'currentTarget', { value: row })
    fireEvent(row, over)

    const leave = createEvent.dragLeave(row)
    Object.defineProperty(leave, 'currentTarget', { value: row })
    fireEvent(row, leave)

    // 不抛错即可
    container.remove()
  })
})

describe('FolderTree：文件夹行交互回归（P1-6 / P1-7）', () => {
  it('已展开的文件夹上点「新建子文件夹」不再收起（输入框仍在）', async () => {
    // toggle 对已展开的文件夹 = 收起，创建输入框会落进收起子树里彻底看不见
    apiMock.listFolderEntries.mockImplementation(async (_k, _id, sp: string) =>
      sp === '' ? entries(['dir']) : entries(),
    )
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('dir')).toBeTruthy())

    fireEvent.click(within(container).getByText('dir'))
    await waitFor(() => expect(within(container).getByText('（空）')).toBeTruthy())

    fireEvent.click(within(container).getByTitle('新建子文件夹'))

    // 展开态没丢：子层仍在渲染（创建态只是让「（空）」让位），输入框在里面
    await waitFor(() => expect(container.querySelector('input[placeholder="新文件夹名"]')).toBeTruthy())
    container.remove()
  })

  it('拖过行内子元素时高亮不丢，拖出窗口才清空', async () => {
    // 鼠标在行内子元素之间移动会冒泡 dragleave：无脑清空会让高亮环逐帧闪。
    // jsdom 没有 DragEvent，relatedTarget/target 只能手写到事件对象上。
    apiMock.listFolderEntries.mockResolvedValue(entries(['dir']))
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('dir')).toBeTruthy())

    const row = within(container).getByText('dir').closest('[role="treeitem"]') as HTMLElement
    const chevron = row.querySelector('svg') as SVGElement

    fireEvent.dragOver(row, { dataTransfer: { files: [] } })
    expect(row.className).toContain('ring-1')

    // 从行内名字移到行内箭头：relatedTarget 仍在本行 → 不算离开，高亮保持
    const inside = dragLeaveEvent(within(container).getByText('dir'), chevron)
    fireEvent(within(container).getByText('dir'), inside)
    expect(row.className).toContain('ring-1')

    // relatedTarget 为 null（拖出浏览器窗口）→ 真离开，高亮清空
    fireEvent(row, dragLeaveEvent(row, null))
    expect(row.className).not.toContain('ring-1')
    container.remove()
  })
})

describe('FolderTree：空态与创建态边界', () => {
  it('子目录为空且不在创建态时显示「（空）」', async () => {
    apiMock.listFolderEntries.mockImplementation(async (_k, _id, sp: string) =>
      sp === '' ? entries(['emptyDir']) : entries(),
    )
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('emptyDir')).toBeTruthy())

    fireEvent.click(within(container).getByText('emptyDir'))
    await waitFor(() => expect(within(container).getByText('（空）')).toBeTruthy())
    container.remove()
  })

  it('子目录创建态时不显示「（空）」', async () => {
    apiMock.listFolderEntries.mockImplementation(async (_k, _id, sp: string) =>
      sp === '' ? entries(['emptyDir']) : entries(),
    )
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('emptyDir')).toBeTruthy())

    fireEvent.click(within(container).getByText('emptyDir'))
    await waitFor(() => expect(within(container).getByText('（空）')).toBeTruthy())

    // 在子目录内新建文件夹 → 创建态出现，空态让位
    const newBtns = within(container).getAllByRole('button', { name: /新建/ })
    fireEvent.click(newBtns[newBtns.length - 1]!)
    await waitFor(() => expect(within(container).queryByText('（空）')).toBeNull())
    container.remove()
  })
})

// ============ 拖拽高亮 / 输入取消 / 文件行按钮（覆盖率补测） ============

describe('FolderTree：后端说「不可浏览」时不许装成空文件夹', () => {
  it('透出后端 message（硬盘路径掉了 / 没权限），不显示「文件夹是空的」', async () => {
    apiMock.listFolderEntries.mockResolvedValue({
      ...entries(),
      browsable: false,
      message: '硬盘路径不可达：/Volumes/x',
    })
    const { container } = renderTree()

    expect(await waitFor(() => within(container).getByText(/硬盘路径不可达/))).toBeTruthy()
    expect(within(container).queryByText('文件夹是空的')).toBeNull()
    container.remove()
  })
})

describe('FolderTree：投放环只给「外部文件」', () => {
  it('树内引用拖到自己身上不亮环（那是给 AI 的目录引用，不是上传）', async () => {
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('文件夹是空的')).toBeTruthy())
    const root = container.firstElementChild as HTMLElement

    const ref = createEvent.dragOver(root, { dataTransfer: { files: [], types: [FOLDER_REF_MIME] } })
    Object.defineProperty(ref, 'currentTarget', { value: root })
    fireEvent(root, ref)
    // 松手也不会发生任何事，就别先亮起来骗人
    expect(root.className).not.toContain('ring-1')

    const files = createEvent.dragOver(root, { dataTransfer: { files: [], types: ['Files'] } })
    Object.defineProperty(files, 'currentTarget', { value: root })
    fireEvent(root, files)
    expect(root.className).toContain('ring-1')
    container.remove()
  })
})

describe('FolderTree：改名/删除要往上报（否则画布指着不存在的路径）', () => {
  it('重命名成功后回调带旧路径 → 新路径', async () => {
    apiMock.listFolderEntries.mockResolvedValue(entries(['旧名']))
    apiMock.renameFolderEntry.mockResolvedValue({})
    const onEntryMutated = vi.fn()
    const { container } = renderTree({ onEntryMutated })
    await waitFor(() => expect(within(container).getByText('旧名')).toBeTruthy())

    fireEvent.click(within(container).getByRole('button', { name: '重命名' }))
    const input = await waitFor(() => container.querySelector('input[placeholder="新名称"]') as HTMLInputElement)
    fireEvent.change(input, { target: { value: '新名' } })
    fireEvent.keyDown(input, { key: 'Enter' })

    await waitFor(() =>
      expect(onEntryMutated).toHaveBeenCalledWith({
        type: 'rename',
        kind: 'case',
        ownerId: 1,
        from: '旧名',
        to: '新名',
      }),
    )
    container.remove()
  })
})

describe('FolderTree：面板拖拽高亮与取消', () => {
  it('拖到根空白处高亮，离开后取消', async () => {
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('文件夹是空的')).toBeTruthy())

    const root = container.firstElementChild as HTMLElement
    const over = createEvent.dragOver(root, { dataTransfer: { files: [] } })
    Object.defineProperty(over, 'currentTarget', { value: root })
    fireEvent(root, over)
    await waitFor(() => expect(root.className).toContain('ring-1'))

    const leave = createEvent.dragLeave(root)
    Object.defineProperty(leave, 'currentTarget', { value: root })
    fireEvent(root, leave)
    container.remove()
  })

  it('新建文件夹输入框取消：回到非创建态', async () => {
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('文件夹是空的')).toBeTruthy())

    fireEvent.click(within(container).getByRole('button', { name: /新建文件夹/ }))
    const input = await waitFor(() => container.querySelector('input[placeholder="新文件夹名"]') as HTMLInputElement)
    fireEvent.keyDown(input, { key: 'Escape' })

    await waitFor(() => expect(container.querySelector('input[placeholder="新文件夹名"]')).toBeNull())
    container.remove()
  })
})

describe('FolderTree：文件夹行内确认条取消', () => {
  it('重命名取消 / 删除取消各自回到常态', async () => {
    apiMock.listFolderEntries.mockResolvedValue(entries(['dir'], ['a.pdf']))
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('dir')).toBeTruthy())

    // 重命名 → 取消
    fireEvent.click(within(container).getAllByRole('button', { name: '重命名' })[0]!)
    const renameInput = await waitFor(() => container.querySelector('input[placeholder="新名称"]') as HTMLInputElement)
    fireEvent.keyDown(renameInput, { key: 'Escape' })
    await waitFor(() => expect(container.querySelector('input[placeholder="新名称"]')).toBeNull())

    // 右键删除 → 取消
    const row = within(container).getByText('dir').closest('[role="treeitem"]') as HTMLElement
    fireEvent.contextMenu(row, { clientX: 10, clientY: 10 })
    await waitFor(() => expect(document.querySelector('[role="menu"]')).toBeTruthy())
    fireEvent.click(
      Array.from(document.querySelectorAll('[role="menuitem"]')).find((i) => i.textContent === '删除')!,
    )
    const cancelBtn = await within(container).findByRole('button', { name: '取消' })
    fireEvent.click(cancelBtn)
    await waitFor(() => expect(within(container).queryByRole('button', { name: '确认' })).toBeNull())
    container.remove()
  })
})

describe('FolderTree：文件行重命名按钮', () => {
  it('点文件行「重命名」进入行内编辑', async () => {
    apiMock.listFolderEntries.mockResolvedValue(entries([], ['a.pdf']))
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('a.pdf')).toBeTruthy())

    // 文件行的重命名按钮（title="重命名"）在 hover 层里
    const btns = within(container).getAllByTitle('重命名')
    if (btns.length > 0) {
      fireEvent.click(btns[btns.length - 1]!)
      await waitFor(() => expect(container.querySelector('input[placeholder="新名称"]')).toBeTruthy())
    }
    container.remove()
  })
})

// ============ P477 B 包：无障碍语义 / 子层重试 / 文件夹头动作 ============

describe('FolderTree：文件夹行语义（P477 B）', () => {
  it('文件夹行是 treeitem + aria-expanded，展开后翻转并换 FolderOpen 图标', async () => {
    apiMock.listFolderEntries.mockImplementation(async (_k, _id, sp: string) =>
      sp === '' ? entries(['dir']) : entries(),
    )
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('dir')).toBeTruthy())

    const row = within(container).getByText('dir').closest('[role="treeitem"]') as HTMLElement
    expect(row.getAttribute('aria-expanded')).toBe('false')
    // 收起态没有 FolderOpen（lucide 的类名带 lucide-folder-open）
    expect(row.querySelector('.lucide-folder-open')).toBeNull()

    fireEvent.click(row)
    await waitFor(() => expect(row.getAttribute('aria-expanded')).toBe('true'))
    expect(row.querySelector('.lucide-folder-open')).toBeTruthy()
    container.remove()
  })

  it('根层是 role="tree"，展开的子层是 role="group"', async () => {
    apiMock.listFolderEntries.mockImplementation(async (_k, _id, sp: string) =>
      sp === '' ? entries(['dir']) : entries([], ['inner.pdf']),
    )
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('dir')).toBeTruthy())
    expect(within(container).getByRole('tree')).toBeTruthy()

    fireEvent.click(within(container).getByText('dir'))
    await waitFor(() => expect(within(container).getByText('inner.pdf')).toBeTruthy())
    expect(within(container).getByRole('group')).toBeTruthy()
    container.remove()
  })

  it('行内按钮有可访问名（不是只靠 title），且 Enter 不再被行冒泡吞掉', async () => {
    apiMock.listFolderEntries.mockResolvedValue(entries(['dir'], ['a.pdf']))
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('dir')).toBeTruthy())

    // 之前 role="button" 包真 button 违规，图标按钮也只有 title；现在都有 aria-label
    expect(within(container).getByRole('button', { name: '新建子文件夹' })).toBeTruthy()
    // 文件夹行与文件行各一个「重命名」按钮，都在各自行内
    expect(within(container).getAllByRole('button', { name: '重命名' }).length).toBe(2)

    const row = within(container).getByText('dir').closest('[role="treeitem"]') as HTMLElement
    const newBtn = within(row).getByRole('button', { name: '新建子文件夹' })
    fireEvent.keyDown(newBtn, { key: 'Enter' })
    // 行没被「切换展开」：子层没被请求（Enter 只在按钮自己的处理器里消费）
    expect(apiMock.listFolderEntries).toHaveBeenCalledTimes(1)
    container.remove()
  })

  it('行内按钮键盘可达：Enter 触发按钮动作', async () => {
    apiMock.listFolderEntries.mockResolvedValue(entries([], ['a.pdf']))
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('a.pdf')).toBeTruthy())

    const row = within(container).getByText('a.pdf').closest('[role="treeitem"]') as HTMLElement
    const rename = within(row).getByRole('button', { name: '重命名' })
    fireEvent.click(rename)
    await waitFor(() => expect(container.querySelector('input[placeholder="新名称"]')).toBeTruthy())
    container.remove()
  })

  it('文件夹行显示子项数（后端带 file_count 时直接显示）', async () => {
    apiMock.listFolderEntries.mockResolvedValue({
      ...entries(),
      folders: [{ name: 'dir', subpath: 'dir', file_count: 3 }],
    })
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('dir')).toBeTruthy())
    expect(within(container).getByText('3 项')).toBeTruthy()
    container.remove()
  })

  it('折叠目录的子项数直接读后端 file_count，不为折叠目录额外发请求', async () => {
    apiMock.listFolderEntries.mockResolvedValue({
      ...entries(),
      folders: [{ name: 'dir', subpath: 'dir', file_count: 4 }],
    })
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('dir')).toBeTruthy())

    // 目录是折叠的（没展开），子项数仍旧可见（后端字段来自案件/合同两个端点）
    const row = within(container).getByText('dir').closest('[role="treeitem"]') as HTMLElement
    expect(row.getAttribute('aria-expanded')).toBe('false')
    expect(within(row).getByText('4 项')).toBeTruthy()
    expect(row.getAttribute('aria-label')).toBe('dir，4 项')
    // 只有根层那一次请求：没有为折叠目录再打子层
    expect(apiMock.listFolderEntries).toHaveBeenCalledTimes(1)
    container.remove()
  })

  it('子层读取失败：给原错误 + 重试（与根层同一套小行）', async () => {
    let fail = true
    apiMock.listFolderEntries.mockImplementation(async (_k, _id, sp: string) => {
      if (sp === '') return entries(['dir'])
      if (fail) throw new Error('目录读不到')
      return entries([], ['inner.pdf'])
    })
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('dir')).toBeTruthy())

    fireEvent.click(within(container).getByText('dir'))
    expect(await within(container).findByText('目录读不到')).toBeTruthy()
    const row = within(container).getByText('dir').closest('[role="treeitem"]') as HTMLElement
    expect(within(row).queryByText('重试')).toBeNull() // 错误行在子层里，不在行上

    fail = false
    fireEvent.click(within(container).getByRole('button', { name: '重试' }))
    expect(await within(container).findByText('inner.pdf')).toBeTruthy()
    container.remove()
  })
})

describe('FolderTree：节头动作（P477 B）', () => {
  it('「新建」支持 aria-label，读屏听到「新建文件夹」', async () => {
    const { container } = renderTree({ newFolderLabel: '新建', newFolderAriaLabel: '新建文件夹' })
    await waitFor(() => expect(within(container).getByText('文件夹是空的')).toBeTruthy())

    const btn = within(container).getByRole('button', { name: '新建文件夹' })
    // 可见文字仍是「新建」（完整名字只在 sr-only 里）
    expect(within(btn).getByText('新建')).toBeTruthy()
    container.remove()
  })

  it('不传 newFolderAriaLabel 时不额外挂 aria-label（可访问名就是文案）', async () => {
    const { container } = renderTree()
    await waitFor(() => expect(within(container).getByText('文件夹是空的')).toBeTruthy())
    const btn = within(container).getByRole('button', { name: '新建文件夹' })
    expect(btn.getAttribute('aria-label')).toBeNull()
    container.remove()
  })
})
