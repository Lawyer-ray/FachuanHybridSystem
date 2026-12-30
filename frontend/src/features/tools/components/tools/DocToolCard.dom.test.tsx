// @vitest-environment jsdom
/**
 * DocToolCard（要素式转换 ⇄ DOC 转 DOCX 合并卡）的切换契约。
 *
 * 这张卡把两件工具塞进一个卡位，最容易退化的就是「切换」本身，所以这里只锁切换相关的不变量：
 * - 默认落在要素式转换（用户最常用的那个），不是 DOC 转 DOCX
 * - 点另一段真的换主体（旧主体卸载、不留两套输入框）
 * - 已选文件提到外壳持有：切走再切回来文件名还在（否则用户得重选一次）
 * - 整卡拖放的扩展名白名单跟着模式走（要素式收 pdf，DOC 转 DOCX 只收 doc）
 * - 历史入口打开的是当前模式那本历史
 * - 切换器用 aria-pressed 暴露状态（读屏与 e2e 都靠它认模式）
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({
  convertDocument: vi.fn(),
  createConverterJob: vi.fn(),
  getConverterJob: vi.fn(),
  listConvertTemplates: vi.fn(async () => []),
  listConverterJobs: vi.fn(async () => ({ items: [], count: 0, page: 1, num_pages: 0 })),
}))

vi.mock('../../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../api')>()
  return { ...actual, ...apiMock }
})
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() } }))
vi.mock('./TemplateCombobox', () => ({
  TemplateCombobox: () => <button type="button">选模板</button>,
}))
vi.mock('./history/ConvertHistoryDialog', () => ({
  ConvertHistoryDialog: ({ open }: { open: boolean }) => (open ? <div>要素式历史</div> : null),
}))
vi.mock('./history/ConverterHistoryDialog', () => ({
  ConverterHistoryDialog: ({ open }: { open: boolean }) => (open ? <div>DOC转DOCX历史</div> : null),
}))

import { toast } from 'sonner'

import { DocToolCard } from './DocToolCard'

function wrap(children: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>
}

function card(container: HTMLElement): HTMLElement {
  const el = container.querySelector('[data-testid="doc-tool-card"]')
  if (!el) throw new Error('doc-tool-card 未渲染')
  return el as HTMLElement
}

const tab = (label: string) => screen.getByRole('button', { name: label })
const isActive = (label: string) => tab(label).getAttribute('aria-pressed') === 'true'

function pickFile(container: HTMLElement, name = 'a.docx') {
  const input = container.querySelector('input[type="file"]') as HTMLInputElement
  fireEvent.change(input, { target: { files: [new File(['x'], name)] } })
}

beforeEach(() => {
  vi.clearAllMocks()
  apiMock.listConvertTemplates.mockResolvedValue([])
})

describe('DocToolCard：默认与切换', () => {
  it('默认是要素式转换', async () => {
    const { container } = render(wrap(<DocToolCard />))
    expect(isActive('要素式转换')).toBe(true)
    expect(isActive('DOC 转 DOCX')).toBe(false)
    // 要素式主体的按钮与脚注在，DOC 转 DOCX 的「开始转换」不在
    expect(container.textContent).toContain('转换')
    expect(container.textContent).toContain('→ 要素式文书')
    expect(container.textContent).not.toContain('开始转换')
    expect(container.textContent).not.toContain('LibreOffice 转换')
    container.remove()
  })

  it('点另一段切到 DOC 转 DOCX，旧主体整块卸载', async () => {
    const { container } = render(wrap(<DocToolCard />))
    fireEvent.click(tab('DOC 转 DOCX'))

    await waitFor(() => expect(isActive('DOC 转 DOCX')).toBe(true))
    expect(container.textContent).toContain('开始转换')
    expect(container.textContent).toContain('LibreOffice 转换')
    expect(container.textContent).not.toContain('→ 要素式文书')
    // 只留当前模式的一个文件输入框（两套都挂 DOM 会让 e2e 的 input 定位飘）
    expect(container.querySelectorAll('input[type="file"]').length).toBe(1)
    container.remove()
  })

  it('点当前模式本身不重复切换（幂等）', async () => {
    const { container } = render(wrap(<DocToolCard />))
    fireEvent.click(tab('要素式转换'))
    expect(isActive('要素式转换')).toBe(true)
    expect(container.textContent).not.toContain('开始转换')
    container.remove()
  })

  it('切走再切回来，已选文件还在（文件状态归外壳持有）', async () => {
    const { container } = render(wrap(<DocToolCard />))
    await waitFor(() => expect(container.textContent).toContain('选择文书'))
    pickFile(container, '起诉状.docx')
    await waitFor(() => expect(container.textContent).toContain('起诉状.docx'))

    fireEvent.click(tab('DOC 转 DOCX'))
    await waitFor(() => expect(container.textContent).toContain('开始转换'))
    fireEvent.click(tab('要素式转换'))
    await waitFor(() => expect(container.textContent).toContain('起诉状.docx'))
    container.remove()
  })
})

describe('DocToolCard：拖放按模式过滤', () => {
  it('要素式模式收 .pdf', async () => {
    const { container } = render(wrap(<DocToolCard />))
    fireEvent.drop(card(container), { dataTransfer: { files: [new File(['x'], '判决.pdf')] } })
    await waitFor(() => expect(container.textContent).toContain('判决.pdf'))
    expect(toast.warning).not.toHaveBeenCalled()
    container.remove()
  })

  it('DOC 转 DOCX 模式拒收 .pdf 并提示', async () => {
    const { container } = render(wrap(<DocToolCard />))
    fireEvent.click(tab('DOC 转 DOCX'))
    fireEvent.drop(card(container), { dataTransfer: { files: [new File(['x'], '判决.pdf')] } })
    await waitFor(() => expect(toast.warning).toHaveBeenCalled())
    expect(container.textContent).toContain('法院下发的旧格式文书')
    container.remove()
  })

  it('DOC 转 DOCX 模式可拖入多个 .doc', async () => {
    const { container } = render(wrap(<DocToolCard />))
    fireEvent.click(tab('DOC 转 DOCX'))
    fireEvent.drop(card(container), {
      dataTransfer: { files: [new File(['x'], 'a.doc'), new File(['x'], 'b.doc')] },
    })
    await waitFor(() => expect(container.textContent).toContain('已选 2 个文件'))
    container.remove()
  })
})

describe('DocToolCard：历史入口', () => {
  it('要素式模式打开要素式历史', async () => {
    const { container } = render(wrap(<DocToolCard />))
    fireEvent.click(screen.getByRole('button', { name: /历史/ }))
    await waitFor(() => expect(container.textContent).toContain('要素式历史'))
    expect(container.textContent).not.toContain('DOC转DOCX历史')
    container.remove()
  })

  it('DOC 转 DOCX 模式打开对应历史', async () => {
    const { container } = render(wrap(<DocToolCard />))
    fireEvent.click(tab('DOC 转 DOCX'))
    fireEvent.click(screen.getByRole('button', { name: /历史/ }))
    await waitFor(() => expect(container.textContent).toContain('DOC转DOCX历史'))
    expect(container.textContent).not.toContain('要素式历史')
    container.remove()
  })
})
