/**
 * 演示帧 · 行级复核清单（「产品里没有」的四帧之一）。
 *
 * ## 干什么
 * 把每一条「机器拿不准」的信号排成一列：严重度色点 + 标题 + 副行（P 页号 · 建议动作），
 * 选中后底部给出它的依据原文和一个「跳到原页」按钮。真产品只有材料树和单条复核弹层，
 * 没有「一次看完全部信号、再决定看哪条」的视角，这一帧补的是这个视角。
 *
 * ## 边界
 * - **选中态由外部持有**：`activeId` + `onPick` 受控，组件内不存 state；
 *   遥控条要能凭 id 直接点某一行（主持人手不动鼠标），状态必须落在调用方。
 * - **不做真跳**：按钮只 `console.log`。真页面要按 `page` 定位阅读器，而演示帧没有阅读器；
 *   假装能跳最后一定跳错页，宁可不跳。
 * - 只吃 `ReviewRow[]`：白名单 import 限制下不能 import feature，行类型就地声明，
 *   由调用方从素材包映射过来。
 *
 * ## 为什么不那样做
 * - **不显示 `kind`**：副行已经要装「P 页号 · 动作」，再加「引擎分歧」就换行；
 *   类别留给调用方做分组/统计，这一帧只负责「哪条最急、点开是什么」。
 * - **色点只表达严重度**，不按类别上色：一处红点就是一条要人管的信号，
 *   类别再配一套颜色会让色点失去唯一的「急缓」含义。
 * - **底部面板常驻**（没选中时给一句提示）：演示里逐条点过去，面板忽隐忽现会跳版。
 * - **列表与详情分栏滚动**：详情可能两三行，跟列表一起滚会让人以为它属于最后一行。
 */

import { useState } from 'react'
import { Check, ExternalLink } from 'lucide-react'

import { cn } from '@/lib/utils'

/** 一条待复核信号（对应后端 ReviewItem 语义，展示侧类型） */
export interface ReviewRow {
  id: string
  /** 信号类别：引擎分歧 / 页面质量 / 跨页不一致 / 段级标记 */
  kind: 'disagreement' | 'quality' | 'inconsistency' | 'segment'
  severity: 'high' | 'medium' | 'low'
  /** 一句话标题 */
  title: string
  /** 页号（「跳到原页」用） */
  page: number
  /** 判定依据：为什么算一条信号 */
  detail: string
  /** 建议动作 */
  action: string
}

export interface ReviewListProps {
  items: ReviewRow[]
  /** 当前选中项 id；无选中传 null */
  activeId: string | null
  onPick: (id: string) => void
}

const SEVERITY_DOT_CLS: Record<ReviewRow['severity'], string> = {
  high: 'bg-status-red',
  medium: 'bg-status-yellow',
  low: 'bg-status-blue',
}

/** 色点对读屏不可见，配一句文字口径（口径与色点一一对应） */
const SEVERITY_TEXT: Record<ReviewRow['severity'], string> = {
  high: '高',
  medium: '中',
  low: '低',
}

const JUMP_BTN_CLS =
  'mt-1.5 flex h-[24px] flex-none items-center gap-1 rounded-[7px] border border-border px-2 text-[10.5px] font-medium text-foreground transition-colors hover:bg-secondary disabled:cursor-not-allowed disabled:opacity-45'

export function ReviewList({ items, activeId, onPick }: ReviewListProps) {
  const [resolvedIds, setResolvedIds] = useState<Record<string, boolean>>({})
  const active = items.find((item) => item.id === activeId) ?? null
  const activeResolved = active ? Boolean(resolvedIds[active.id]) : false

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden rounded-[12px] border border-border bg-card">
      <p className="flex-none border-b border-border px-3 py-1.5 text-[11px] text-muted-foreground">
        双引擎分歧自动归集，最终裁决权归主办律师。
      </p>

      {items.length === 0 ? (
        <p className="min-h-0 flex-1 px-3 py-4 text-[12px] text-muted-foreground">
          还没有待复核的信号：分段与识别都没报出分歧时，这里保持空白。
        </p>
      ) : (
        <ul className="min-h-0 flex-1 space-y-[2px] overflow-y-auto px-1.5 py-1.5">
          {items.map((item) => {
            const done = Boolean(resolvedIds[item.id])
            return (
              <li key={item.id}>
                <button
                  type="button"
                  onClick={() => onPick(item.id)}
                  aria-current={item.id === activeId ? 'true' : undefined}
                  className={cn(
                    'flex w-full items-start gap-2 rounded-[8px] px-2.5 py-2 text-left transition-colors',
                    item.id === activeId ? 'bg-secondary ring-1 ring-border' : 'hover:bg-secondary/60',
                  )}
                >
                  <span
                    aria-hidden
                    className={cn(
                      'mt-[6px] h-[7px] w-[7px] flex-none rounded-full',
                      done ? 'bg-status-green' : SEVERITY_DOT_CLS[item.severity],
                    )}
                  />
                  <span className="sr-only">严重度：{SEVERITY_TEXT[item.severity]}。</span>
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-1.5">
                      <span className="truncate text-[12px] font-medium text-foreground">{item.title}</span>
                      {done ? (
                        <span className="ml-auto shrink-0 rounded-full bg-status-green-bg px-1.5 py-0.5 text-[9.5px] font-semibold text-status-green">
                          已裁决
                        </span>
                      ) : null}
                    </span>
                    <span className="mt-[2px] block truncate text-[11px] text-muted-foreground">
                      P{item.page} · {item.action}
                    </span>
                  </span>
                </button>
              </li>
            )
          })}
        </ul>
      )}

      <div className="flex-none border-t border-border bg-secondary/25 px-3 py-2.5">
        {active ? (
          <>
            <div className="text-[11px] font-medium text-muted-foreground">选中项依据 · 第 {active.page} 页</div>
            <p className="mt-1 text-[12px] leading-[1.55] text-foreground">{active.detail}</p>
          </>
        ) : (
          <p className="text-[11.5px] text-muted-foreground">点上面任一条，这里给出它的依据原文。</p>
        )}
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={!active}
            onClick={() => {
              if (!active) return
              setResolvedIds((prev) => ({ ...prev, [active.id]: !prev[active.id] }))
            }}
            className={cn(
              'inline-flex h-[26px] items-center gap-1 rounded-[7px] px-2.5 text-[11px] font-medium transition-colors disabled:opacity-45',
              activeResolved
                ? 'border border-status-green/40 bg-status-green-bg text-status-green'
                : 'bg-foreground text-background hover:opacity-90',
            )}
          >
            <Check className="size-3" aria-hidden />
            {activeResolved ? '已采纳引擎 A（可撤销）' : '采纳引擎 A 并确认'}
          </button>
          <button
            type="button"
            disabled={!active}
            onClick={() => {
              if (!active) return
              console.log('[demo/litigation] 跳到原页', active.id, `P${active.page}`)
            }}
            className={cn(JUMP_BTN_CLS, 'mt-0 h-[26px]')}
          >
            <ExternalLink className="h-3 w-3" aria-hidden />
            跳到原页
          </button>
        </div>
      </div>
    </div>
  )
}
