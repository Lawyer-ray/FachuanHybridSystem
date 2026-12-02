/**
 * 「法院短信自动接收 → 转发服务器 → 逐段解析」的演示动画（**仅演示栈**）。
 *
 * ## 为什么要有它
 *
 * 讲稿第四幕是「只要短信送达到律师手机上……机器人就会自动监听接收处理」。而弹窗原本
 * 一打开就是「处理完成」，观众看不到两件最关键的事：短信是**怎么进来的**、机器人是
 * **在服务器上**处理的。现场主持人也没有任何可点的东西——这段动画就是那句话的画面。
 *
 * ## 三段的时间线（全部经演示慢放旋钮）
 *
 * 1. `phone`：手机卡片 + 「新短信」气泡（发送人 12368），正文先出「正在接收…」再落字；
 * 2. `forward`：三个数据包从手机滑向服务器节点，进度条 0→100%，文案「自动转发 · 无需律师操作」；
 * 3. `process`：服务器节点亮绿后，复用真实弹窗同款 `StageSteps` 把五段逐段推完，
 *    到「发送通知」即停（**不会**把通知演成律师发的），随后 `onSettled()` 交回真实成功态。
 *
 * ## 边界
 *
 * - 只做展示：不发请求、不写库、不改任何业务状态；
 * - 点一下面板任意处 = 跳过动画直接到终态（现场永远留一条退路）；
 * - `prefers-reduced-motion: reduce` 命中就立刻交回，不排任何定时器。
 */
import { useEffect, useRef, useState } from 'react'

import { Check, MessageSquare, Server, Smartphone, Wifi } from 'lucide-react'

import { pacedMs, useDemoPace } from '@/features/demo'
import { cn } from '@/lib/utils'

import { StageSteps } from '../dialog/StageSteps'

/** 手机接收（正常速度）：够念出「短信刚到律师手机上」 */
const PHONE_MS = 2200
/** 转发到服务器：够念出「机器人把它转给服务器，不需要律师动手」 */
const FORWARD_MS = 2200
/** 服务器里每一段处理停留：与真实弹窗的阶段感一致 */
const STAGE_MS = 900
/** 正文从「正在接收…」落到真实短信文案的时刻 */
const TEXT_REVEAL_MS = 700

type Phase = 'phone' | 'forward' | 'process' | 'done'

function prefersReducedMotion(): boolean {
  return typeof window.matchMedia === 'function' && window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

const PHASE_LABEL: Record<Exclude<Phase, 'done'>, string> = {
  phone: '手机收到新短信',
  forward: '自动转发到服务器',
  process: '服务器解析与归位',
}

export function SmsIngestFlow({
  smsText,
  sender = '12368',
  courtName,
  stages,
  playing,
  onSettled,
}: {
  smsText: string
  sender?: string
  courtName?: string
  /** 与真实弹窗同一份阶段表（`stagesFor(source)`），保证画面和产品口径一致 */
  stages: readonly string[]
  /** true = 从第一帧重演；false = 不动（由父组件在弹窗打开时置 true） */
  playing: boolean
  onSettled: () => void
}): React.ReactElement {
  const pace = useDemoPace()
  const [phase, setPhase] = useState<Phase>('done')
  const [stage, setStage] = useState(0)
  const [textShown, setTextShown] = useState(false)
  const settledRef = useRef(false)

  const settle = () => {
    if (settledRef.current) return
    settledRef.current = true
    setTextShown(true)
    setStage(stages.length)
    setPhase('done')
    onSettled()
  }

  useEffect(() => {
    if (!playing) return
    settledRef.current = false
    setStage(0)
    setTextShown(false)

    if (prefersReducedMotion()) {
      settledRef.current = true
      setPhase('done')
      setStage(stages.length)
      setTextShown(true)
      onSettled()
      return
    }

    setPhase('phone')
    const timers: number[] = []
    const at = (delay: number, run: () => void) => {
      timers.push(window.setTimeout(run, delay))
    }

    const phone = pacedMs(PHONE_MS, pace)
    const forward = pacedMs(FORWARD_MS, pace)
    const stageMs = pacedMs(STAGE_MS, pace)

    at(pacedMs(TEXT_REVEAL_MS, pace), () => setTextShown(true))
    at(phone, () => setPhase('forward'))

    // 服务器阶段：逐段推进到最后一格就停（不越到「已发送」之后）
    for (let i = 0; i < stages.length; i += 1) {
      at(phone + forward + i * stageMs, () => {
        setPhase('process')
        setStage(i)
      })
    }
    at(phone + forward + stages.length * stageMs, settle)

    return () => {
      for (const id of timers) window.clearTimeout(id)
    }
    // settle 是幂等的（settledRef 守门），故意不进依赖表：它每次渲染都是新函数，
    // 进依赖表会让动画在每次 setState 后重排定时器。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [playing, pace, stages.length])

  const stageIndex = Math.min(stage, stages.length)
  const label = phase === 'done' ? '处理完成' : PHASE_LABEL[phase]

  return (
    <section
      aria-label="短信通知链路演示"
      title="点一下可直接跳到结果"
      onClick={settle}
      className="cursor-pointer rounded-[12px] border border-border bg-secondary/25 p-3"
    >
      <div className="mb-2.5 flex flex-wrap items-center gap-2">
        <MessageSquare className="h-3.5 w-3.5 flex-none text-muted-foreground" aria-hidden />
        <b className="text-[12.5px] font-semibold text-foreground">短信通知链路</b>
        <span className="rounded-full border border-border bg-card px-1.5 py-[1px] text-[10px] text-muted-foreground">
          自动 · 无需律师操作
        </span>
        <span aria-live="polite" className="ml-auto text-[11px] text-muted-foreground">
          {label}
        </span>
      </div>

      <div className="flex flex-wrap items-stretch gap-3">
        {/* ── 手机 ── */}
        <div className="flex w-[240px] flex-none flex-col rounded-[18px] border border-border bg-card px-2.5 pb-2 pt-1.5 shadow-xs">
          <div className="mb-1 flex items-center justify-between text-[9.5px] text-muted-foreground">
            <span>09:41</span>
            <span className="flex items-center gap-1">
              <Wifi className="h-2.5 w-2.5" aria-hidden /> 中国移动
            </span>
          </div>
          <div className="flex items-center gap-1.5 text-[10.5px] text-muted-foreground">
            <Smartphone className="h-3 w-3" aria-hidden />
            短信息
            <span className="ml-auto rounded-full bg-status-red-bg px-1.5 text-[9.5px] text-status-red">1 条未读</span>
          </div>
          <div
            className={cn(
              'mt-1.5 rounded-[10px] rounded-tl-[3px] border border-border bg-secondary/60 px-2 py-1.5 transition-opacity duration-200',
              phase === 'phone' ? 'opacity-100' : 'opacity-90',
            )}
          >
            <div className="text-[10px] text-muted-foreground">
              {sender}
              {courtName ? ` · ${courtName}` : ''}
            </div>
            <p className="mt-0.5 line-clamp-4 text-[11px] leading-[1.5] text-foreground">
              {textShown ? smsText : '正在接收…'}
            </p>
          </div>
          <div className="mt-1.5 flex items-center gap-1.5 text-[10px] text-muted-foreground">
            <span className={cn('h-1.5 w-1.5 rounded-full', phase === 'phone' ? 'animate-pulse bg-status-blue' : 'bg-status-green')} />
            {phase === 'phone' ? '机器人正在监听短信' : '已接收'}
          </div>
        </div>

        {/* ── 转发链路 ── */}
        <div className="flex min-w-[150px] flex-1 flex-col justify-center gap-1.5">
          <div className="relative h-6">
            <div className="absolute inset-x-0 top-1/2 h-[2px] -translate-y-1/2 rounded bg-border" />
            <div
              className="absolute top-1/2 h-[2px] -translate-y-1/2 rounded bg-status-blue transition-all duration-700 ease-out"
              style={{ width: phase === 'phone' ? '0%' : '100%' }}
            />
            {[0, 1, 2].map((i) => (
              <span
                key={i}
                className={cn(
                  'absolute top-1/2 h-1.5 w-1.5 -translate-y-1/2 rounded-full bg-status-blue transition-all duration-700 ease-out',
                  phase === 'phone' ? 'opacity-0' : 'opacity-100',
                )}
                style={{ left: phase === 'phone' ? '0%' : `${34 + i * 26}%`, transitionDelay: `${i * 90}ms` }}
              />
            ))}
          </div>
          <p className="text-center text-[10.5px] leading-[1.5] text-muted-foreground">
            {phase === 'phone' ? '等待转发…' : '自动转发到服务器 · 无需律师操作'}
          </p>
        </div>

        {/* ── 服务器 ── */}
        <div
          className={cn(
            'flex w-[190px] flex-none items-center gap-2 rounded-[10px] border px-2.5 py-2 transition-colors',
            phase === 'process' || phase === 'done'
              ? 'border-status-green/40 bg-status-green-bg'
              : 'border-border bg-card',
          )}
        >
          <Server
            className={cn('h-4 w-4 flex-none', phase === 'process' || phase === 'done' ? 'text-status-green' : 'text-muted-foreground')}
            aria-hidden
          />
          <div className="min-w-0">
            <div className="text-[11.5px] font-medium text-foreground">法穿服务器</div>
            <div className="text-[10px] text-muted-foreground">
              {phase === 'phone' ? '等待接收' : phase === 'forward' ? '接收中…' : '已接收 · 开始解析'}
            </div>
          </div>
          {phase === 'done' && <Check className="ml-auto h-4 w-4 flex-none text-status-green" aria-hidden />}
        </div>
      </div>

      {/* ── 服务器里的五段（与真实弹窗同款步进器） ── */}
      {phase === 'process' || phase === 'done' ? (
        <div className="mt-2.5 rounded-[10px] border border-border bg-card px-2 py-1.5">
          <StageSteps steps={stages} current={stageIndex} />
        </div>
      ) : null}
    </section>
  )
}
