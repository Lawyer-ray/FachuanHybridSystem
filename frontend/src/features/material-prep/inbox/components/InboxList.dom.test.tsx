// @vitest-environment jsdom
import { act, fireEvent, render } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import type { InboxRow } from '../types'
import { InboxList } from './InboxList'

vi.mock('../hooks/use-inbox', () => ({ useReturnedFilings: () => ({ data: [] }) }))
vi.mock('../hooks/use-attachment-thumbnail', () => ({
  useAttachmentThumbnail: () => ({ state: 'loading' }),
}))
vi.mock('./AttachmentPreview', () => ({ AttachmentPreview: () => <div role="dialog" /> }))

function message(id: number): InboxRow {
  const date = '2020-01-01T12:00:00Z'
  return {
    id,
    subject: `邮件 ${id}`,
    source_type: 'imap',
    source_name: '邮箱',
    sender: '测试发件人',
    recipient: '',
    received_at: date,
    created_at: date,
    has_attachments: true,
    attachment_count: 2,
    attachments: [0, 1].map((part_index) => ({
      filename: `${part_index}.pdf`,
      original_filename: `${part_index}.pdf`,
      size: 1024,
      content_type: 'application/pdf',
      part_index,
    })),
    uploaded_by_id: null,
    uploaded_by_name: '',
  urgency_tag: '',
    status: 'todo',
    segs: 0,
    named: 0,
    pages: 0,
    mats: 0,
    types: [],
    compose: '',
    is_read: false,
    upload_link_title: '',
    upload_contract_name: '',
  }
}

const props = {
  rows: Array.from({ length: 200 }, (_, i) => message(i + 1)),
  isLoading: false,
  error: null,
  onRetry: vi.fn(),
  source: 'imap',
  search: '',
  unreadOnly: false,
  activeId: null,
  onSelect: vi.fn(),
  viewMode: 'list',
} as const

// jsdom 不排版：只模拟浏览器报告的相交集合与实际盒高，行、卡、按钮都走真组件。
function viewport() {
  type Entry = { target: Element; isIntersecting: boolean; boundingClientRect: { height: number } }
  const items = new Set<Element>()
  const roots: IntersectionObserverInit[] = []
  let notify: (entries: Entry[]) => void
  vi.stubGlobal('IntersectionObserver', class {
    constructor(callback: typeof notify, options: IntersectionObserverInit) {
      notify = callback
      roots.push(options)
    }
    observe(item: Element) { items.add(item) }
    unobserve(item: Element) { items.delete(item) }
    disconnect() { items.clear() }
  })
  function show(visible: Element[], height = 64) {
    const entries = [...items].map((target) => ({
      target,
      isIntersecting: visible.includes(target),
      boundingClientRect: { height },
    }))
    act(() => notify(entries))
  }
  return { items, roots, show }
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

const previewButton = 'button[aria-label^="预览"]'

it.each(['list', 'grid'] as const)('%s：200 封邮件首尾滚动只挂附近详情，不截断分组和主操作', (viewMode) => {
  vi.stubGlobal('IntersectionObserver', undefined)
  const full = render(<InboxList {...props} viewMode={viewMode} />)
  expect(full.container.querySelectorAll(previewButton)).toHaveLength(200)
  const fullSize = full.container.querySelectorAll('*').length
  full.unmount()

  const { roots, items, show } = viewport()
  const { container, unmount } = render(<InboxList {...props} viewMode={viewMode} />)
  const scroller = container.firstElementChild!
  expect(roots).toHaveLength(1)
  expect(roots[0]?.root).toBe(scroller)
  expect(items.size).toBe(200)
  expect(container.querySelector('h3')?.textContent).toContain('(200)')
  expect(container.querySelectorAll('button[aria-label^="打开："]')).toHaveLength(200)
  const size = viewMode === 'list' ? 24 : 40
  const slots = [...items]
  expect(container.querySelectorAll('*').length).toBeLessThan(fullSize * 0.4)
  show(slots.slice(0, size))
  expect(slots[0]?.querySelector(previewButton)).toBeTruthy()
  expect(slots.at(-1)?.querySelector(previewButton)).toBeNull()

  scroller.scrollTop = 9000
  show(slots.slice(-size))
  expect(scroller.scrollTop).toBe(9000)
  expect(slots[0]?.querySelector(previewButton)).toBeNull()
  expect(slots.at(-1)?.querySelector(previewButton)).toBeTruthy()
  expect(container.querySelectorAll('*').length).toBeLessThan(fullSize * 0.4)
  fireEvent.click(container.querySelector('[aria-label="打开：邮件 200"]')!)
  expect(props.onSelect).toHaveBeenCalledWith(props.rows.at(-1))
  unmount()
  expect(items.size).toBe(0)
})

it.each(['list', 'grid'] as const)('%s：离屏用实测高度，再次相交时恢复自适应并可重新测高', (viewMode) => {
  const { show } = viewport()
  const { container } = render(<InboxList {...props} viewMode={viewMode} />)
  const slot = container.querySelector<HTMLElement>('li, article')!
  const property = viewMode === 'list' ? 'height' : 'minHeight'
  show([], 103.5)
  expect(slot.style[property]).toBe('103.5px')
  show([slot])
  expect(slot.style[property]).toBe('')
  expect(slot.querySelector(previewButton)).toBeTruthy()
  show([], 159)
  expect(slot.style[property]).toBe('159px')
})

it.each(['list', 'grid'] as const)('%s：键盘焦点先于相交回调时也能访问附件，离屏不丢焦点', (viewMode) => {
  const { show } = viewport()
  const { container } = render(<InboxList {...props} viewMode={viewMode} />)
  const open = container.querySelector<HTMLButtonElement>('[aria-label="打开：邮件 199"]')!
  const slot = open.parentElement!
  expect(slot.querySelector(previewButton)).toBeNull()
  act(() => open.focus())
  expect(document.activeElement).toBe(open)
  const preview = slot.querySelector<HTMLButtonElement>(previewButton)!
  act(() => preview.focus())
  show([])
  expect(document.activeElement).toBe(preview)
  act(() => preview.blur())
  expect(slot.querySelector(previewButton)).toBeNull()
})

it('离屏的深链选中行仍高亮；筛选缩短至一条时断开观察并显示完整操作', () => {
  const { items, show } = viewport()
  const { container, rerender } = render(<InboxList {...props} />, { reactStrictMode: true })
  rerender(<InboxList {...props} activeId={200} />)
  show([])
  const selected = container.querySelector('[aria-label="打开：邮件 200"]')!.parentElement!
  expect(selected.classList.contains('bg-secondary/70')).toBe(true)
  expect(selected.querySelector(previewButton)).toBeTruthy()
  rerender(<InboxList {...props} rows={props.rows.slice(180, 181)} />)
  expect(items.size).toBe(0)
  expect(container.querySelectorAll(previewButton)).toHaveLength(1)
  expect(container.querySelector('[aria-label="打开：邮件 181"]')).toBeTruthy()
})

it('卡片预览保留触发按钮，滚动跨组不改变各组计数', () => {
  const { show } = viewport()
  const rows = [{ ...message(201), received_at: new Date().toISOString() }, ...props.rows]
  const { container } = render(<InboxList {...props} rows={rows} viewMode="grid" />)
  const trigger = container.querySelector(previewButton)!
  fireEvent.click(trigger)
  show([])
  expect(container.contains(trigger)).toBe(true)
  expect(container.querySelector('[role="dialog"]')).toBeTruthy()
  expect([...container.querySelectorAll('h3 span')].map((el) => el.textContent)).toEqual(['(1)', '(200)'])
  expect(props.onSelect).not.toHaveBeenCalled()
})

it('行内展开与附件预览在滚动时保留，附件操作不会选中邮件', () => {
  const { show } = viewport()
  const { container } = render(<InboxList {...props} />)
  const [expanded, previewed] = container.querySelectorAll('li')
  fireEvent.click(expanded!.querySelector('[aria-label="展开附件列表"]')!)
  fireEvent.click(previewed!.querySelector(previewButton)!)
  show([])
  expect(expanded!.querySelector('[aria-expanded="true"]')).toBeTruthy()
  expect(expanded!.querySelectorAll('ul li')).toHaveLength(2)
  expect(previewed!.querySelector('[role="dialog"]')).toBeTruthy()
  expect(props.onSelect).not.toHaveBeenCalled()
})
