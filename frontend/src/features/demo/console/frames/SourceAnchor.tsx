/**
 * ③ 回源站的行级锚点帧：左栏「这一项凭什么成立」，右栏「原件第 N 页的逐行正文」。
 *
 * 干什么：举证项（itemName + purpose）配若干 AnchorItem；点左栏任一锚点，右栏翻到该锚点
 * 所在页，把第 line 行用 status-yellow 高亮，并 scrollIntoView 到滚动区中间——演示时观众
 * 自己就能看到「这句话落在原件的哪一行」。
 *
 * 边界（刻意不做的三件事）：
 * 1. **不做真解析**：右栏正文直接用 `anchor.context` 渲染，不切 PDF、不调后端。
 *    `context` 只可能是「整页逐行文本」（AnchorItem 没有 offset 字段，若当成「摘几行
 *    上下文」，就没有任何绝对行号可对齐，高亮必然指错行）；`line` 是 **1 起的页面行号**
 *    （与印在原件上的行号一致，不是数组下标），即 `context[i]` 必为第 `i + 1` 行。
 *    真行级定位要靠后端返回 page + bbox，不在本帧的能力范围内。
 *    某条 fixture 的 `line` 与 `quote` 对不上时，**改 fixture**，不在这里做 ±1 偏移猜测——
 *    猜对了是巧合、猜错了就是把演示里唯一的可信依据偷偷调包。
 * 2. **不做翻页器**：当前页完全由被选中的锚点决定，不给上一页/下一页按钮——演示只需要
 *    「点证据 → 跳原件」这一条路径；多一个翻页控件会让人误以为产品已能按页/按行检索。
 * 3. **不校验 quote 是否真出现在 context 里**：演示 fixture 由上游保证一致，本帧只做展示，
 *    不在这里做文本比对（比对失败该报给谁、怎么降级，都不是一个展示组件的职责）。
 *
 * 底部那句「每一行都带原页坐标：双击右栏正文的那一行，就回到原件那一页并框出对应块。」
 * 是**口径句**，必须与产品真实能力一致：
 *
 * - 产品**已到块级**（`SegmentRow.tsx:176` 双击右栏 Markdown 的一行 → `onLocateBlock` →
 *   滚到原页 + 高亮那个框；`use-goto-page.ts:88` 是这条路的唯一实现）。所以不许再写
 *   「产品只到页级」——那是本帧写于产品升级之前的旧口径，属于**低估**，同样会误导评委。
 * - 但也不许写成「行级」：后端给的是**块**坐标（`blocks[].rect`），不是印刷行号。
 *   本帧右栏之所以有行号，是因为 `context` 是整页逐行文本；把展示层的行号说成产品的
 *   行级能力，就又变成夸大。
 * - 改这一段时同步改 `SegmentRow` 的双击实现与 `DemoEvidenceAnchor` 的能力描述，
 *   三处任何一处单独漂移，现场就会「说的和点的不是同一件事」。
 */

import { useEffect, useRef, useState } from 'react'
import { cn } from '@/lib/utils'

/** 一条行级锚点：页码 + 行号 + 被引用的原句 + 该页逐行正文（下标 0 对应第 1 行）。 */
export interface AnchorItem {
  page: number
  line: number
  quote: string
  context: string[]
}

export interface SourceAnchorProps {
  anchors: AnchorItem[]
  itemName: string
  purpose: string
}

/**
 * 滚动定位走 data 属性 + 容器内查询，不走逐行 ref 表：行数由 fixture 决定（可达上百行），
 * 每行挂一个 ref 回调会让每次 render 都重新 attach 一遍，收益为零。
 * 选择器与行上的 `data-source-line` 必须同名（就这一处引用，改名两边一起改）。
 */
function lineSelector(line: number): string {
  return `[data-source-line="${line}"]`
}

export function SourceAnchor({ anchors, itemName, purpose }: SourceAnchorProps) {
  const [activeIndex, setActiveIndex] = useState(0)
  const scrollerRef = useRef<HTMLDivElement | null>(null)

  // 锚点集变化（换举证项）时 activeIndex 可能越界，回退到第一条。
  const active: AnchorItem | undefined = anchors[activeIndex] ?? anchors[0]

  // 依赖只写 active：锚点对象变了（换了一条证据 / 换了举证项）就要重新定位到新行。
  useEffect(() => {
    const scroller = scrollerRef.current
    if (scroller === null || active === undefined) return
    const target = scroller.querySelector<HTMLElement>(lineSelector(active.line))
    // jsdom 没有实现 scrollIntoView，可选调用保证组件在测试环境里也只是「不滚」而非崩。
    target?.scrollIntoView?.({ block: 'center' })
  }, [active])

  return (
    <div className="flex flex-col gap-2.5">
      <div className="grid items-stretch gap-2.5 md:grid-cols-2">
        <section className="flex min-w-0 flex-col rounded-[12px] border border-border bg-card">
          <div className="border-b border-border px-3 py-2">
            <div className="flex items-center gap-2">
              <span className="truncate text-[12.5px] font-semibold text-foreground">{itemName}</span>
              <span className="flex-none text-[10.5px] text-muted-foreground">
                {anchors.length} 处锚点
              </span>
            </div>
            <p className="mt-0.5 text-[11px] leading-[1.6] text-muted-foreground">
              用来证明：{purpose}
            </p>
          </div>

          {anchors.length === 0 ? (
            <p className="px-3 py-3 text-[11.5px] text-muted-foreground">（本项没有可回源的锚点）</p>
          ) : (
            <ul className="max-h-[320px] space-y-1.5 overflow-auto p-2">
              {anchors.map((anchor, i) => {
                const selected = i === activeIndex
                return (
                  <li key={`${anchor.page}-${anchor.line}-${i}`}>
                    <button
                      type="button"
                      aria-pressed={selected}
                      onClick={() => setActiveIndex(i)}
                      className={cn(
                        'w-full rounded-[8px] border px-2.5 py-1.5 text-left transition-colors',
                        selected
                          ? 'border-status-yellow/50 bg-status-yellow-bg'
                          : 'border-border bg-secondary/60 hover:border-status-yellow/40',
                      )}
                    >
                      <span className="font-mono text-[9px] text-muted-foreground">
                        第 {anchor.page} 页 · 第 {anchor.line} 行
                      </span>
                      <span className="mt-0.5 block text-[11.5px] leading-[1.6] text-foreground">
                        「{anchor.quote}」
                      </span>
                    </button>
                  </li>
                )
              })}
            </ul>
          )}
        </section>

        <section className="flex min-w-0 flex-col overflow-hidden rounded-[12px] border border-border bg-secondary/45">
          <div className="flex items-center justify-between border-b border-border bg-card px-3.5 py-2.5">
            <div>
              <span className="text-[13px] font-semibold text-foreground">
                {active === undefined ? '原件' : `原件 · 第 ${active.page} 页`}
              </span>
              <p className="mt-0.5 text-[11px] text-muted-foreground">
                扫描件 OCR 文本层 · 高亮行即为证据摘录出处
              </p>
            </div>
            {active ? (
              <span className="rounded-full bg-status-yellow-bg px-2.5 py-0.5 font-mono text-[11px] font-semibold text-foreground ring-1 ring-status-yellow/50">
                定位第 {active.line} 行
              </span>
            ) : null}
          </div>

          <div ref={scrollerRef} className="max-h-[380px] overflow-auto p-3.5">
            {active === undefined ? (
              <p className="px-1.5 text-[12px] text-muted-foreground">（没有可显示的原件页）</p>
            ) : (
              <div className="rounded-[6px] border border-border bg-background px-4 py-4 font-serif shadow-sm">
                <div className="mb-2.5 flex items-center justify-between border-b border-dashed border-border pb-1.5 font-sans text-[10.5px] text-muted-foreground">
                  <span>{itemName}</span>
                  <span className="font-mono">PAGE {String(active.page).padStart(2, '0')} / 45</span>
                </div>
                {active.context.map((text, i) => {
                  const lineNo = i + 1
                  const hit = lineNo === active.line
                  return (
                    <div
                      key={lineNo}
                      data-source-line={lineNo}
                      className={cn(
                        'flex items-start gap-2.5 rounded-[4px] px-2 py-[2px] transition-colors',
                        hit && 'bg-status-yellow-bg ring-1 ring-status-yellow/70',
                      )}
                    >
                      <span className="w-[20px] flex-none select-none text-right font-mono text-[10px] leading-[1.9] text-muted-foreground/60">
                        {lineNo}
                      </span>
                      <span className={cn('min-h-[1.8em] min-w-0 flex-1 whitespace-pre-wrap text-[12.5px] leading-[1.8] text-foreground', hit && 'font-semibold')}>
                        {text}
                      </span>
                      {hit ? (
                        <span className="mt-1 shrink-0 rounded bg-status-yellow px-1.5 py-0.5 font-sans text-[9.5px] font-semibold text-foreground">
                          锚点命中
                        </span>
                      ) : null}
                    </div>
                  )
                })}
              </div>
            )}
          </div>
        </section>
      </div>

      <p className="text-[10.5px] leading-[1.6] text-muted-foreground">
        每一行都带原页坐标：双击右栏正文的那一行，就回到原件那一页并框出对应块。
      </p>
    </div>
  )
}
