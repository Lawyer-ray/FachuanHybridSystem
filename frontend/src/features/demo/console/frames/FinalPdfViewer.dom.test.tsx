// @vitest-environment jsdom
/**
 * 第 15 步「整卷 Final 案卷 PDF」阅读器的行为契约。
 *
 * ## 为什么这些断言值得存在
 *
 * 这一块是给评委看「25 页卷宗真的成型了」的那一眼，而它替代的是浏览器自带的 PDF 插件
 * （无头 Chromium 里根本没装插件，截图一片空白）。所以这里钉的不是「pdf.js 能跑」，
 * 而是**现场不能出洋相**的那几条：
 *
 * 1. **首屏页画进 canvas 之前一直留骨架**：文档解析完成 ≠ 第一页已可见，提前撤骨架
 *    就是观众看到一块白框；骨架还带 300ms 延迟（短于它的请求不该闪一下）。
 * 2. **任何一步失败都要给「新窗口打开」的退路**：取字节 404、pdf.js 解析炸、
 *    某页渲染失败——三种都得落到同一个兜底入口，而不是白屏。
 * 3. **页码是唯一真相**：按钮翻页、输入框回车跳页、失焦收敛、越界夹取，
 *    四条路径都必须回到同一个 `page`；组字途中的回车（PIT-006）不算跳页。
 * 4. **自动巡览走完就停，不循环**：循环会让人以为卷宗没翻完；「暂停 / 继续」要真的
 *    能接管（主持人现场讲慢了就得停）。
 *
 * pdf.js 与字节请求全部 mock：单测里不解析真 PDF，也不联网。
 */

import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { FinalPdfViewer } from './FinalPdfViewer'

/** pdf.js 的两个出口：动态 import 拿到的是这个替身 */
const pdfLib = vi.hoisted(() => ({ loadPdfDocument: vi.fn(), renderPdfPage: vi.fn() }))
vi.mock('@/lib/pdf', () => pdfLib)

const PDF_URL = 'blob:demo-final-pdf'

/** 画出来的 canvas：组件会把它的 className 改写成满宽样式后塞进容器 */
function makeCanvas(label: string): HTMLCanvasElement {
  const canvas = document.createElement('canvas')
  canvas.textContent = label
  return canvas
}

/** 让字节请求挂住不返回（用于「骨架必须一直在」那条） */
function stubFetchHanging(): void {
  vi.stubGlobal(
    'fetch',
    vi.fn(() => new Promise(() => undefined)),
  )
}

function okResponse() {
  return { ok: true, status: 200, arrayBuffer: () => Promise.resolve(new ArrayBuffer(8)) }
}

function stubFetchOk(): void {
  vi.stubGlobal(
    'fetch',
    vi.fn(() => Promise.resolve(okResponse())),
  )
}

/** 手动控制 resolve/reject 时刻的 promise：用来复现「响应迟到」的竞态 */
function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

/** 冲干净「动态 import → fetch → 解析 → 画页」这条异步链（假定时器下不靠 sleep） */
async function settle(ms = 0): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
}

function pageInput(): HTMLInputElement {
  return screen.getByLabelText('跳转到页码') as HTMLInputElement
}

/** 通过按钮找「上一页 / 下一页」——它们没有 aria-label，只有可见文案 */
function navButton(name: '上一页' | '下一页'): HTMLButtonElement {
  return screen.getByRole('button', { name }) as HTMLButtonElement
}

async function renderLoaded(props: { autoTour?: { pages: number[]; stepMs?: number } } = {}) {
  const utils = render(<FinalPdfViewer pdfUrl={PDF_URL} {...props} />)
  await settle()
  return utils
}

beforeEach(() => {
  vi.useFakeTimers()
  pdfLib.loadPdfDocument.mockResolvedValue({ numPages: 25 })
  pdfLib.renderPdfPage.mockImplementation((_doc: unknown, page: number) => Promise.resolve(makeCanvas(`page-${page}`)))
  stubFetchOk()
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('FinalPdfViewer：加载态与骨架', () => {
  it('骨架延迟 300ms 才出现（短于它的请求不该闪一下），期间页码显示「共 — 页」', async () => {
    stubFetchHanging()
    render(<FinalPdfViewer pdfUrl={PDF_URL} />)

    // 首帧就在延迟窗口内：骨架不允许出现
    expect(screen.queryByText('正在渲染 Final 案卷 PDF…')).toBeNull()
    await settle(299)
    expect(screen.queryByText('正在渲染 Final 案卷 PDF…')).toBeNull()

    await settle(1)
    expect(screen.getByText('正在渲染 Final 案卷 PDF…')).toBeTruthy()
    // 文档还没解析出来：页数不能显示 0，也不能显示未定义
    expect(screen.getByText(/共 — 页/)).toBeTruthy()
    expect(navButton('上一页').disabled).toBe(true)
    expect(navButton('下一页').disabled).toBe(true)
    expect(pageInput().disabled).toBe(true)
  })

  it('解析成功后画第一页、撤骨架，并按 blob URL 建缓存 key（同一份卷宗只解析一次）', async () => {
    const { container } = await renderLoaded()

    expect(screen.getByText(/共 25 页/)).toBeTruthy()
    expect(screen.queryByText('正在渲染 Final 案卷 PDF…')).toBeNull()
    expect(pdfLib.loadPdfDocument).toHaveBeenCalledWith(`demo-final-pdf:${PDF_URL}`, expect.any(ArrayBuffer))
    // 第一页真的画进容器了（canvas 是 pdf.js 的产物，不是 iframe）
    const canvas = container.querySelector('canvas')
    expect(canvas?.textContent).toBe('page-1')
    expect(canvas?.className).toContain('mx-auto block')
    expect(navButton('上一页').disabled).toBe(true)
    expect(navButton('下一页').disabled).toBe(false)
  })

  it('「新窗口打开」始终指向同一个 blob URL（内嵌不灵时主持人有第二条路）', async () => {
    await renderLoaded()
    const link = screen.getByRole('link', { name: /新窗口打开/ }) as HTMLAnchorElement
    expect(link.getAttribute('href')).toBe(PDF_URL)
    expect(link.getAttribute('target')).toBe('_blank')
  })
})

describe('FinalPdfViewer：三条失败路径都落到「新窗口打开」', () => {
  it('取字节非 2xx：显示 HTTP 状态 + 兜底链接，骨架撤掉', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve({ ok: false, status: 404 })))
    render(<FinalPdfViewer pdfUrl={PDF_URL} />)
    await settle()

    expect(screen.getByText('内嵌渲染没起来，改用新窗口打开')).toBeTruthy()
    expect(screen.getByText('HTTP 404')).toBeTruthy()
    expect(screen.queryByText('正在渲染 Final 案卷 PDF…')).toBeNull()
    const fallback = screen.getByRole('link', { name: /新窗口打开 Final 案卷 PDF/ }) as HTMLAnchorElement
    expect(fallback.getAttribute('href')).toBe(PDF_URL)
  })

  it('pdf.js 解析失败且没有可读文案：退回「案卷 PDF 读取失败」', async () => {
    pdfLib.loadPdfDocument.mockRejectedValue({})
    render(<FinalPdfViewer pdfUrl={PDF_URL} />)
    await settle()

    expect(screen.getByText('案卷 PDF 读取失败')).toBeTruthy()
    expect(screen.getByText('内嵌渲染没起来，改用新窗口打开')).toBeTruthy()
  })

  it('某页渲染失败：报出具体页号（这样现场知道是坏在第几页）', async () => {
    const { rerender } = await renderLoaded()
    pdfLib.renderPdfPage.mockRejectedValue({})
    fireEvent.click(navButton('下一页'))
    await settle()
    rerender(<FinalPdfViewer pdfUrl={PDF_URL} />)
    await settle()

    expect(screen.getByText('第 2 页渲染失败')).toBeTruthy()
  })
})

describe('FinalPdfViewer：迟到的响应不许盖掉当前卷宗', () => {
  it('换 url 后旧卷宗才回来：结果被丢弃，页数仍是新卷宗的', async () => {
    const slow = deferred<ReturnType<typeof okResponse>>()
    vi.stubGlobal(
      'fetch',
      vi.fn().mockImplementationOnce(() => slow.promise).mockImplementation(() => Promise.resolve(okResponse())),
    )
    pdfLib.loadPdfDocument.mockImplementation((key: string) =>
      Promise.resolve({ numPages: key.includes('blob:a') ? 99 : 25 }),
    )

    const { rerender } = render(<FinalPdfViewer pdfUrl="blob:a" />)
    await settle()
    rerender(<FinalPdfViewer pdfUrl="blob:b" />)
    await settle()
    expect(screen.getByText(/共 25 页/)).toBeTruthy()

    slow.resolve(okResponse())
    await settle()
    // 旧请求回来时组件已在看 blob:b：不许把 99 页写进页数（观众会看到卷宗「变长了」）
    expect(screen.getByText(/共 25 页/)).toBeTruthy()
    expect(screen.queryByText(/共 99 页/)).toBeNull()
  })

  it('换 url 后旧卷宗才报错：不许把失败横幅盖到已经画好的新卷宗上', async () => {
    const slow = deferred<ReturnType<typeof okResponse>>()
    vi.stubGlobal(
      'fetch',
      vi.fn().mockImplementationOnce(() => slow.promise).mockImplementation(() => Promise.resolve(okResponse())),
    )

    const { rerender } = render(<FinalPdfViewer pdfUrl="blob:a" />)
    await settle()
    rerender(<FinalPdfViewer pdfUrl="blob:b" />)
    await settle()
    expect(screen.getByText(/共 25 页/)).toBeTruthy()

    slow.reject(new Error('网络掉了'))
    await settle()
    expect(screen.queryByText('内嵌渲染没起来，改用新窗口打开')).toBeNull()
  })

  it('翻页途中又翻回来：慢那一页画好后不许替换当前页的 canvas', async () => {
    const { container } = await renderLoaded()
    const slowPage = deferred<HTMLCanvasElement>()
    pdfLib.renderPdfPage.mockImplementationOnce(() => slowPage.promise)

    fireEvent.click(navButton('下一页'))
    await settle()
    fireEvent.click(navButton('上一页'))
    await settle()

    slowPage.resolve(makeCanvas('page-2-late'))
    await settle()
    expect(container.querySelector('canvas')?.textContent).toBe('page-1')
  })

  it('翻页途中又翻回来：慢那一页渲染失败也不许报错（人已经在别的页上了）', async () => {
    await renderLoaded()
    const slowPage = deferred<HTMLCanvasElement>()
    pdfLib.renderPdfPage.mockImplementationOnce(() => slowPage.promise)

    fireEvent.click(navButton('下一页'))
    await settle()
    fireEvent.click(navButton('上一页'))
    await settle()

    slowPage.reject({})
    await settle()
    expect(screen.queryByText('第 2 页渲染失败')).toBeNull()
  })
})

describe('FinalPdfViewer：页码是唯一真相', () => {
  it('按钮翻页把输入框拉回同一个值；到页尾「下一页」禁用', async () => {
    await renderLoaded()

    fireEvent.click(navButton('下一页'))
    await settle()
    expect(pageInput().value).toBe('2')
    expect(navButton('上一页').disabled).toBe(false)

    fireEvent.click(navButton('上一页'))
    await settle()
    expect(pageInput().value).toBe('1')
    expect(navButton('上一页').disabled).toBe(true)

    fireEvent.click(navButton('下一页'))
    await settle()
    // 直接跳到最后一页验证边界：输入框越界会被夹到 totalPages
    fireEvent.change(pageInput(), { target: { value: '99' } })
    fireEvent.keyDown(pageInput(), { key: 'Enter' })
    await settle()
    expect(pageInput().value).toBe('25')
    expect(navButton('下一页').disabled).toBe(true)
  })

  it('输入 0 / 非数字回车：分别夹到第 1 页与退回当前页（不把 page 变成 NaN）', async () => {
    await renderLoaded()

    fireEvent.change(pageInput(), { target: { value: '7' } })
    fireEvent.keyDown(pageInput(), { key: 'Enter' })
    await settle()
    expect(pageInput().value).toBe('7')

    fireEvent.change(pageInput(), { target: { value: '0' } })
    fireEvent.keyDown(pageInput(), { key: 'Enter' })
    await settle()
    expect(pageInput().value).toBe('1')

    fireEvent.change(pageInput(), { target: { value: 'abc' } })
    fireEvent.keyDown(pageInput(), { key: 'Enter' })
    await settle()
    expect(pageInput().value).toBe('1')
  })

  it('输入法组字途中的回车不算跳页（PIT-006：中文输入法上屏不是执行）', async () => {
    await renderLoaded()

    fireEvent.change(pageInput(), { target: { value: '9' } })
    fireEvent.keyDown(pageInput(), { key: 'Enter', isComposing: true })
    await settle()
    // 没有跳页：输入框保留手打的内容，页码仍是第 1 页
    expect(pageInput().value).toBe('9')
    expect(navButton('上一页').disabled).toBe(true)

    fireEvent.keyDown(pageInput(), { key: 'Enter' })
    await settle()
    expect(pageInput().value).toBe('9')
    expect(navButton('上一页').disabled).toBe(false)
  })

  it('失焦也算跳页（主持人打完就点别处，不用非得敲回车）', async () => {
    await renderLoaded()

    fireEvent.change(pageInput(), { target: { value: '5' } })
    fireEvent.blur(pageInput())
    await settle()
    expect(pageInput().value).toBe('5')
    expect(pdfLib.renderPdfPage).toHaveBeenLastCalledWith(expect.anything(), 5, 1400)
  })

  it('换 url（重新取到卷宗）时页码与已画内容回到第 1 页', async () => {
    await renderLoaded()
    fireEvent.click(navButton('下一页'))
    await settle()
    expect(pageInput().value).toBe('2')

    render(<FinalPdfViewer pdfUrl="blob:another-pdf" />)
    await settle()
    expect(pdfLib.loadPdfDocument).toHaveBeenLastCalledWith('demo-final-pdf:blob:another-pdf', expect.any(ArrayBuffer))
    expect(screen.getAllByLabelText('跳转到页码').map((el) => (el as HTMLInputElement).value)).toContain('1')
  })
})

describe('FinalPdfViewer：自动巡览（第 15 步要让人看到卷宗里面装着起诉状与证据）', () => {
  it('按给定页序逐页翻、停在最后一页不循环；「暂停 / 继续」能接管', async () => {
    await renderLoaded({ autoTour: { pages: [1, 2, 3], stepMs: 100 } })

    const pause = screen.getByRole('button', { name: '暂停巡览' })
    expect(pause.getAttribute('aria-pressed')).toBe('true')

    // 暂停：到点也不许翻
    fireEvent.click(pause)
    const resume = screen.getByRole('button', { name: '继续巡览' })
    expect(resume.getAttribute('aria-pressed')).toBe('false')
    await settle(500)
    expect(pageInput().value).toBe('1')

    // 继续：走完 1 → 2 → 3 后停住
    fireEvent.click(resume)
    await settle(100)
    expect(pageInput().value).toBe('2')
    await settle(100)
    expect(pageInput().value).toBe('3')
    await settle(1_000)
    expect(pageInput().value).toBe('3')
  })

  it('不传 stepMs 时按默认 2.2s 停留（太快像闪光弹）', async () => {
    await renderLoaded({ autoTour: { pages: [1, 2] } })
    await settle(2_199)
    expect(pageInput().value).toBe('1')
    await settle(1)
    expect(pageInput().value).toBe('2')
  })

  it('不传 autoTour 就没有巡览按钮（普通阅读只认人的操作）', async () => {
    await renderLoaded()
    expect(screen.queryByRole('button', { name: /巡览/ })).toBeNull()
  })

  it('当前页不在页序里：不自动翻（主持人已自己跳走，巡览不该抢回方向盘）', async () => {
    await renderLoaded({ autoTour: { pages: [2, 3], stepMs: 100 } })
    await settle(500)
    expect(pageInput().value).toBe('1')
  })

  it('页序里下一页超出总页数：不翻（脏数据不该把页码打到 99）', async () => {
    pdfLib.loadPdfDocument.mockResolvedValue({ numPages: 3 })
    await renderLoaded({ autoTour: { pages: [1, 99], stepMs: 100 } })
    await settle(500)
    expect(pageInput().value).toBe('1')
    expect(screen.getByText(/共 3 页/)).toBeTruthy()
  })
})
