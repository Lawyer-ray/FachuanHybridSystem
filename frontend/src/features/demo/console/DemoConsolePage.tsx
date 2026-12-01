/**
 * 诉讼线演示控制台（真机演示的「讲解台」）。
 *
 * ## 它不是什么
 *
 * 它**不是**一套假的业务页面。每一站的主体都在真系统里：控制台只做三件事——
 *   1. 显示这一站的讲稿、预算与「去真页面」的直达按钮（真路由，新窗口打开，
 *      控制台不丢状态）；
 *   2. 承载 4 个产品里没有的展示帧（分段结果表 / 复核清单 / 行级锚点 / 并排对照）；
 *   3. 承载 3 个外部系统的 mock 落地页（OA / 一张网 / 微信）。
 *
 * ## 为什么用新窗口而不是同窗口跳转
 *
 * 真机演示时主持人要一边讲一边操作：控制台留在自己的窗口里，真页面在另一个窗口，
 * 讲完一站 Alt-Tab 回来切下一站，控制台的进度和讲稿不会丢。
 *
 * ## 数据
 *
 * 全部来自素材包 `HS_YJ_PACK`（法穿测试集 02-诉讼线）。换素材 = 换一个 pack 对象。
 */

import { useEffect, useState } from 'react'

import { ArrowUpRight, ExternalLink, Timer } from 'lucide-react'

import { cn } from '@/lib/utils'

import { STATIONS, TOTAL_SECONDS, type Station } from './stations'
import { HS_YJ_PACK } from './packs/hs-yj'
import { enableDemoMode } from './demo-mode'
import { SkipCard, StationBody } from './panels/StationPanels'

const PACK = HS_YJ_PACK

function mmss(sec: number): string {
  return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, '0')}`
}

export function DemoConsolePage() {
  const [index, setIndex] = useState(0)
  const [elapsed, setElapsed] = useState(0)

  // 进控制台即开启演示模式：遥控条会挂在 AppShell 上，跟着真页面走
  useEffect(() => {
    enableDemoMode()
  }, [])

  useEffect(() => {
    const t = window.setInterval(() => setElapsed((n) => n + 1), 1000)
    return () => window.clearInterval(t)
  }, [])

  const station = STATIONS[index]!

  return (
    <div className="min-h-screen bg-secondary/30 pb-10">
      <header className="border-b border-border bg-background">
        <div className="mx-auto flex w-[min(1360px,96vw)] items-center gap-3 py-2.5">
          <div className="grid size-7 place-items-center rounded-[7px] bg-foreground text-[11px] font-bold text-background">法</div>
          <div className="min-w-0">
            <div className="truncate text-[13.5px] font-semibold leading-tight">{PACK.title}</div>
            <div className="truncate text-[10.5px] leading-tight text-muted-foreground">
              {PACK.cause} · {PACK.court} · 标的 {PACK.amount.toLocaleString('zh-CN', { minimumFractionDigits: 2 })}
            </div>
          </div>
          <div className="ml-auto flex items-center gap-2 text-[11px] text-muted-foreground">
            <Timer className="size-3.5" />
            <span className={cn('tabular-nums', elapsed > TOTAL_SECONDS && 'text-status-yellow')}>
              {mmss(elapsed)} / {mmss(TOTAL_SECONDS)}
            </span>
            <a href="/demo-litigation/open-source.html" className="ml-2 inline-flex items-center gap-1 rounded-full border border-border px-2 py-0.5 hover:text-foreground">
              开源成果 <ArrowUpRight className="size-3" />
            </a>
          </div>
        </div>
      </header>

      <div className="mx-auto grid w-[min(1360px,96vw)] grid-cols-[210px_minmax(0,1fr)] gap-3 pt-3">
        {/* 站导航 */}
        <nav className="flex flex-col gap-0.5">
          {STATIONS.map((s, i) => (
            <button
              key={s.id}
              type="button"
              onClick={() => setIndex(i)}
              className={cn(
                'flex items-center gap-2 rounded-[7px] px-2 py-1.5 text-left text-[11.5px] transition-colors',
                i === index ? 'bg-foreground text-background' : 'text-muted-foreground hover:bg-card hover:text-foreground',
              )}
            >
              <span className="truncate font-medium">{s.label}</span>
              <span className={cn('ml-auto tabular-nums', i === index ? 'text-background/60' : 'text-muted-foreground/60')}>
                {s.seconds}s
              </span>
            </button>
          ))}
          <p className="mt-2 px-2 text-[10px] leading-relaxed text-muted-foreground">
            ← / → 切站 · 真页面另开窗口 · 演完按收尾页
          </p>
        </nav>

        {/* 站主体 */}
        <main className="min-w-0">
          <StationHead station={station} />
          {station.kind === 'skip' ? <SkipCard station={station} /> : <StationBody id={station.id} />}
        </main>
      </div>
    </div>
  )
}

function StationHead({ station }: { station: Station }) {
  return (
    <div className="mb-2 flex items-center gap-2 rounded-[10px] border border-border bg-card px-3 py-2">
      <span className="rounded-full bg-foreground px-2 py-[1px] text-[10.5px] font-semibold text-background">{station.label}</span>
      <span className="truncate text-[12px] text-muted-foreground">{station.caption}</span>
      {station.cue ? <span className="ml-auto hidden truncate text-[11.5px] text-foreground xl:block">「{station.cue}」</span> : null}
      {/* ② 写纸没有独立页面（富表单在首页弹窗里），给它一个首页入口 */}
      {(() => {
        const href = station.path ?? (station.id === 'project' ? '/' : null)
        return href ? (
        <a
          href={href}
          target="_blank"
          rel="noreferrer"
          className="ml-2 inline-flex shrink-0 items-center gap-1 rounded-full bg-foreground px-2.5 py-1 text-[11px] font-medium text-background hover:opacity-90"
        >
          打开真页面 <ExternalLink className="size-3" />
        </a>
        ) : null
      })()}
    </div>
  )
}
