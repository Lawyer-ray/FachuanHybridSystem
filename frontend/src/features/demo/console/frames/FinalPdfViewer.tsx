/**
 * 第 15 步的 Final 案卷 PDF 阅读器（pdf.js 真渲染，替代原先的 `<iframe src={blobUrl}>`）。
 *
 * ## 为什么不用 iframe
 *
 * 内嵌 PDF 由浏览器自带的 PDF 插件负责画：无头 Chromium 根本没装插件（截图一片空白），
 * 真机 Chrome 也可能因插件安全策略把它降级成空框。pdf.js 把页面画进 canvas，显示结果
 * 只取决于本应用自己的 JS，演示现场不看浏览器心情。
 *
 * ## 为什么 pdf.js 走动态 import
 *
 * 它 ~1MB（`app/preload.ts` 里预处理域为此整域懒加载）。`/demo/litigation` 本身已经是
 * 异步 chunk（`features/demo/index.ts` 的 `DemoConsolePageLazy`），静态 import 不会进首屏包；
 * 但演示控制台是**开场就打开**的页面，把 1MB 挂进它的首屏依赖只是把等待前移到开场——
 * 这里等真正翻到第 15 步、要渲染 PDF 时才拉，与取卷宗字节并行。
 *
 * ## 边界（刻意不做的三件事）
 *
 * 1. **只有「适配宽度」一种缩放**：canvas 按固定像素宽渲染、CSS 撑满容器。多一个缩放档就
 *    要多一套「渲染宽度 vs 显示宽度」的状态，而演示只要求「看得清 + 能翻页」。
 * 2. **不注册任何全局键盘监听**：回车与左右方向键由 `DemoCuebar` / `DemoCountdownOverlay`
 *    统一推进演示步骤（见 `demo-mode.ts`），这里抢走一个就会把现场剧本打乱——翻页只认
 *    本组件内的按钮与页码输入框（回车跳页）。
 * 3. **不碰 blob URL 的生命周期**：`pdfUrl` 由父级 `DemoConsolePage` 创建并在卸载时 revoke，
 *    本组件只 fetch 它**一次**（取全量字节）再交给 pdf.js 的文档缓存（同 key 只解析一次），
 *    不会按页回源，也不会把 25 页整份卷宗重复拉多次。
 */

import { useEffect, useRef, useState } from 'react'

import { ChevronLeft, ChevronRight, ExternalLink } from 'lucide-react'

import { Skeleton, SkeletonStatus } from '@/components/shared/Skeleton'
import { errMessage } from '@/lib/errors'

import { pacedMs } from '../demo-mode'
import { useDemoPace } from '../use-demo-pace'

/** pdf.js 的公开出口只从 `@/lib/pdf` 取（worker/wasm 初始化在它里面，绕不过去）。
 *  这里只用 `type` 位置的 `import()` 借类型，不产生运行时依赖。 */
type PdfLib = typeof import('@/lib/pdf')
type PdfDoc = Awaited<ReturnType<PdfLib['loadPdfDocument']>>

/** 渲染位图宽度：面板在投屏上是整列宽（约 1400 CSS px），按 900 的默认宽画再撑上去字会发虚 */
const RENDER_WIDTH = 1400

/** 巡览每页停留（正常档）：翻页太快像闪光弹，慢放档经 `pacedMs` 拉到 4400ms 才像人在翻 */
const AUTO_TOUR_STEP_MS = 2_200

const NAV_BUTTON =
  'inline-flex items-center gap-0.5 rounded-[6px] border border-border px-1.5 py-1 text-[11px] font-medium text-foreground hover:bg-secondary disabled:opacity-35'

/**
 * @param autoTour 演示用「自动巡览」：按给定页序自己翻，每页停留 `stepMs`（按当前慢放档换算）。
 *   为什么要它：第 15 步的论点是「25 页卷宗**成型**了」，而打开只看第 1 页（封面）
 *   等于给观众看一张表格。巡览会依次翻到封面 → 登记表 → 目录 → 正文首几页，
 *   让人看到里面真的装着起诉状与证据，而不是只有一张皮。
 *   主持人的讲稿节奏与它无关：条上有「暂停 / 继续」，也可以直接点页码接管。
 */
export function FinalPdfViewer({
  pdfUrl,
  autoTour,
}: {
  pdfUrl: string
  autoTour?: { pages: number[]; stepMs?: number }
}) {
  const hostRef = useRef<HTMLDivElement | null>(null)
  const [doc, setDoc] = useState<PdfDoc | null>(null)
  const [numPages, setNumPages] = useState(0)
  const [page, setPage] = useState(1)
  const [pageInput, setPageInput] = useState('1')
  /** 首屏页画进 canvas 之前一直留骨架：文档解析完成 ≠ 第一页已可见 */
  const [painted, setPainted] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // 取字节 → 解析文档。缓存 key 用 blob URL：同一份卷宗只解析一次，来回切步骤也不重拉。
  useEffect(() => {
    let alive = true
    setDoc(null)
    setNumPages(0)
    setPage(1)
    setPainted(false)
    setError(null)
    void (async () => {
      try {
        const { loadPdfDocument } = await import('@/lib/pdf')
        const response = await fetch(pdfUrl)
        if (!response.ok) throw new Error(`HTTP ${response.status}`)
        const loaded = await loadPdfDocument(`demo-final-pdf:${pdfUrl}`, await response.arrayBuffer())
        if (!alive) return
        setNumPages(loaded.numPages)
        setDoc(loaded)
      } catch (e) {
        if (alive) setError(errMessage(e, '案卷 PDF 读取失败'))
      }
    })()
    return () => {
      alive = false
    }
  }, [pdfUrl])

  // 换页只重画当前页：新页画好才 `replaceChildren`，旧页留在原地，翻页不闪白。
  useEffect(() => {
    const host = hostRef.current
    if (!doc || !host) return
    let cancelled = false
    void (async () => {
      try {
        const { renderPdfPage } = await import('@/lib/pdf')
        const canvas = await renderPdfPage(doc, page, RENDER_WIDTH)
        if (cancelled) return
        canvas.className = 'mx-auto block h-auto w-full rounded-[4px] bg-white shadow-[0_2px_14px_rgba(0,0,0,0.16)]'
        host.replaceChildren(canvas)
        setPainted(true)
      } catch (e) {
        if (!cancelled) setError(errMessage(e, `第 ${page} 页渲染失败`))
      }
    })()
    return () => {
      cancelled = true
    }
  }, [doc, page])

  // 页码是唯一真相：按钮翻页后把输入框拉回同一个值
  useEffect(() => {
    setPageInput(String(page))
  }, [page])

  const totalPages = Math.max(numPages, 1)

  const pace = useDemoPace()
  // 自动巡览：只在文档解析出来之后开始，逐页走完就停（不循环——循环会让人以为没走完）
  const [touring, setTouring] = useState(Boolean(autoTour))
  useEffect(() => {
    if (!autoTour || !touring || numPages === 0) return
    const stepMs = pacedMs(autoTour.stepMs ?? AUTO_TOUR_STEP_MS, pace)
    const idx = autoTour.pages.indexOf(page)
    if (idx < 0 || idx >= autoTour.pages.length - 1) return
    const timer = window.setTimeout(() => {
      const next = autoTour.pages[idx + 1]
      if (next != null && next <= numPages) {
        setPage(next)
        setPageInput(String(next))
      }
    }, stepMs)
    return () => window.clearTimeout(timer)
  }, [autoTour, page, numPages, touring, pace])

  const gotoPage = (raw: string) => {
    const parsed = Number.parseInt(raw, 10)
    if (!Number.isFinite(parsed)) {
      setPageInput(String(page))
      return
    }
    const next = Math.min(Math.max(parsed, 1), totalPages)
    setPage(next)
    // 页码没变（如已在第 3 页又输 3）时 [page] 不触发，输入框要在这里就地收敛
    setPageInput(String(next))
  }

  return (
    <div>
      <div className="flex flex-wrap items-center gap-1.5 border-b border-border px-3 py-1.5">
        {autoTour ? (
          <button
            type="button"
            className={NAV_BUTTON}
            onClick={() => setTouring((v) => !v)}
            aria-pressed={touring}
            title="自动巡览：按封面 → 登记表 → 目录 → 正文依次翻页"
          >
            {touring ? '暂停巡览' : '继续巡览'}
          </button>
        ) : null}
        <button type="button" className={NAV_BUTTON} onClick={() => setPage((p) => Math.max(1, p - 1))} disabled={!doc || page <= 1}>
          <ChevronLeft className="size-3" aria-hidden />
          上一页
        </button>
        <button type="button" className={NAV_BUTTON} onClick={() => setPage((p) => Math.min(totalPages, p + 1))} disabled={!doc || page >= totalPages}>
          下一页
          <ChevronRight className="size-3" aria-hidden />
        </button>
        <span className="ml-1 inline-flex items-center gap-1 text-[11px] text-muted-foreground">
          第
          <input
            value={pageInput}
            onChange={(e) => setPageInput(e.target.value)}
            onBlur={() => gotoPage(pageInput)}
            onKeyDown={(e) => {
              // 输入法回车的尾随窗口（PIT-006）：组字途中的 Enter 不是「跳页」
              if (e.key !== 'Enter' || e.nativeEvent.isComposing) return
              e.preventDefault()
              gotoPage(pageInput)
            }}
            inputMode="numeric"
            aria-label="跳转到页码"
            disabled={!doc}
            className="w-11 rounded-[5px] border border-border bg-background px-1 py-0.5 text-center font-mono text-[11px] text-foreground disabled:opacity-35"
          />
          页 · 共 {doc ? numPages : '—'} 页
        </span>
        <a
          href={pdfUrl}
          target="_blank"
          rel="noreferrer"
          className="ml-auto inline-flex items-center gap-1 text-[11px] font-medium underline underline-offset-4"
        >
          新窗口打开
          <ExternalLink className="size-3" aria-hidden />
        </a>
      </div>

      <div className="relative h-[460px] overflow-auto bg-secondary/30 p-3">
        <div ref={hostRef} />
        {!error && (!doc || !painted) ? (
          <SkeletonStatus text="正在渲染 Final 案卷 PDF…" className="absolute inset-0 bg-card/95 p-3">
            <div className="mx-auto flex h-full max-w-[560px] flex-col gap-2.5 rounded-[4px] border border-border bg-background p-5">
              <Skeleton className="h-4 w-2/3" />
              <Skeleton className="h-3 w-full" />
              <Skeleton className="h-3 w-11/12" />
              <Skeleton className="mt-1 h-[45%] w-full" />
              <Skeleton className="h-3 w-10/12" />
              <Skeleton className="h-3 w-9/12" />
            </div>
          </SkeletonStatus>
        ) : null}
        {error ? (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-card/95 px-6 text-center">
            <p className="text-[12.5px] font-medium text-foreground">内嵌渲染没起来，改用新窗口打开</p>
            <p className="max-w-[380px] text-[11.5px] leading-relaxed text-muted-foreground">{error}</p>
            <a
              href={pdfUrl}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 rounded-[8px] bg-foreground px-3 py-1.5 text-[11.5px] font-medium text-background hover:opacity-90"
            >
              新窗口打开 Final 案卷 PDF
              <ExternalLink className="size-3" aria-hidden />
            </a>
          </div>
        ) : null}
      </div>
    </div>
  )
}
