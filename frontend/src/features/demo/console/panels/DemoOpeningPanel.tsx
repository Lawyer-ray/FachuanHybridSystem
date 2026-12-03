/**
 * 开场介绍（第 1 页）：先讲清"今天演谁、演什么"，再进第 1 幕。
 *
 * 为什么要有它：从开场页按回车直接落到预处理阅读器，观众还没听到"这是什么案子"
 * 就已经在看 45 页扫描件了。这一页把三件事一次说清——**谁（当事人/标的/法院）**、
 * **今天走哪九站**、**怎么翻页（回车）**，然后主持人按回车进第 1 幕。
 *
 * 版式刻意做成"讲台提纲"而不是营销大屏：左上是案件事实，右侧是九站目录，
 * 底部一条操作提示。字都不大，投屏上读的是结构，不是字号。
 */
import { CornerDownLeft } from 'lucide-react'

import { STATIONS } from '../stations'

export function DemoOpeningPanel({
  caseName,
  targetAmount,
  courtName,
  started,
  onStartTimer,
  onStart,
}: {
  caseName: string
  targetAmount?: string
  courtName?: string
  /** 倒计时是否已经起表（起表前按钮是「开始」，起表后才是「下一幕」） */
  started: boolean
  /** 第一次点击：只启动 4:55，仍停在开场页 */
  onStartTimer: () => void
  /** 第二次点击：进第 1 幕 */
  onStart: () => void
}): React.ReactElement {
  return (
    <div className="flex h-full flex-col">
      <div className="grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)_minmax(0,1.05fr)] items-start gap-4">
        {/* 左：本案 */}
        <section className="flex flex-col rounded-[12px] border border-border bg-secondary/20 px-4 py-4">
          <div className="text-[10.5px] font-medium tracking-wide text-muted-foreground">演示案件</div>
          <h1 className="mt-1.5 text-[19px] font-semibold leading-[1.35] text-foreground">{caseName}</h1>
          <dl className="mt-3.5 flex flex-col gap-1.5 text-[12px]">
            <div className="flex gap-2">
              <dt className="w-[52px] flex-none text-muted-foreground">标的额</dt>
              <dd className="font-medium text-foreground">{targetAmount ? `¥${targetAmount}` : '—'}</dd>
            </div>
            <div className="flex gap-2">
              <dt className="w-[52px] flex-none text-muted-foreground">受理法院</dt>
              <dd className="text-foreground">{courtName || '—'}</dd>
            </div>
            <div className="flex gap-2">
              <dt className="w-[52px] flex-none text-muted-foreground">材料</dt>
              <dd className="text-foreground">45 页混装扫描件 · 15 类 33 份</dd>
            </div>
            <div className="flex gap-2">
              <dt className="w-[52px] flex-none text-muted-foreground">争议构成</dt>
              <dd className="text-foreground">货款 348,000.00 ＋ 违约金 26,928.87</dd>
            </div>
            <div className="flex gap-2">
              <dt className="w-[52px] flex-none text-muted-foreground">角色</dt>
              <dd className="text-foreground">原告代理（一审）</dd>
            </div>
          </dl>

          <button
            type="button"
            onClick={started ? onStart : onStartTimer}
            className="mt-5 inline-flex items-center gap-2 self-start rounded-[8px] bg-foreground px-3 py-1.5 text-[12px] font-medium text-background transition-opacity hover:opacity-90"
          >
            <CornerDownLeft className="size-3.5" aria-hidden />
            {started ? '下一幕：进入第一幕' : '开始（启动 4:55）'}
          </button>
        </section>

        {/* 右：九站目录 */}
        <section className="flex min-h-0 flex-col rounded-[12px] border border-border bg-card px-3 py-2.5">
          <div className="mb-1.5 flex items-baseline gap-2">
            <b className="text-[12.5px] font-semibold">今天的九站</b>
            <span className="text-[10.5px] text-muted-foreground">回车逐步推进 · 每站一间真实业务现场</span>
          </div>
          <ol className="flex min-h-0 flex-1 flex-col justify-between overflow-hidden text-[11.5px] leading-[1.5]">
            {STATIONS.map((station) => (
              <li key={station.id} className="flex gap-2 border-b border-border-light py-[3px] last:border-b-0">
                <span className="w-[74px] flex-none text-muted-foreground">{station.label}</span>
                <span className="min-w-0 flex-1 truncate text-foreground">{station.caption}</span>
              </li>
            ))}
          </ol>
        </section>
      </div>
    </div>
  )
}
