/**
 * 「法院短信自动接收 → 转发服务器 → 逐段解析」的演示动画（**仅演示栈**）。
 *
 * ## 为什么要有它
 *
 * 讲稿第四幕是「只要短信送达到律师手机上……机器人就会自动监听接收处理」。而弹窗原本
 * 一打开就是「处理完成」，观众看不到两件最关键的事：短信是**怎么进来的**、机器人是
 * **在服务器上**处理的。现场主持人也没有任何可点的东西——这段动画就是那句话的画面。
 *
 * ## 版式（为什么长这样）
 *
 * 三个节点必须读成**一条从左到右的流水线**，所以：
 * - 用固定三列网格 `手机 | 链路 | 服务器`，**不允许换行**（早期版本用 flex-wrap，
 *   弹窗一窄就把服务器折到第二行，中间那条线孤零零悬在空白里，像三个不相干的盒子）；
 * - 手机/服务器都是**紧凑卡片**，高度由内容决定、垂直居中，不拉满；
 * - 五段处理是**横向流水线**（点 + 连接线），不是竖排大块列表——它是"服务器里的加工顺序"，
 *   横向才读得出"顺着往后走"，也把纵向空间还给下面的正文。
 *
 * ## 三段的时间线（全部经演示慢放旋钮）
 *
 * 1. `phone`：手机收到 12368 短信，正文先「正在接收…」再落字；
 * 2. `forward`：三个数据包沿链路滑向服务器，连接线由灰变蓝、进度填充；
 * 3. `process`：服务器亮绿后，五段横向流水线逐段点亮，到「发送通知」即停
 *    （**不会**把通知演成律师发的），随后 `onSettled()` 交回真实成功态。
 *
 * ## 边界
 *
 * - 只做展示：不发请求、不写库、不改任何业务状态；
 * - 点一下面板任意处 = 跳过动画直接到终态（现场永远留一条退路）；
 * - `prefers-reduced-motion: reduce` 命中就立刻交回，不排任何定时器。
 */
import { useEffect, useRef, useState } from 'react'

import { Check, MessageSquare, Server, Smartphone } from 'lucide-react'

import { pacedMs, useDemoPace } from '@/features/demo'
import { cn } from '@/lib/utils'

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
  stages,
  playing,
  onSettled,
}: {
  smsText: string
  sender?: string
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
    // settle 幂等（settledRef 守门），故意不进依赖表：它每次渲染都是新函数，
    // 进依赖表会让动画在每次 setState 后重排定时器。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [playing, pace, stages.length])

  const reachedServer = phase === 'process' || phase === 'done'
  const label = phase === 'done' ? '处理完成' : PHASE_LABEL[phase]

  return (
    <section
      aria-label="短信通知链路演示"
      title="点一下可直接跳到结果"
      onClick={settle}
      className="cursor-pointer rounded-[12px] border border-border bg-secondary/20 px-3 py-2.5"
    >
      {/* ── 头部：一行读完「这是什么 + 谁在动 + 现在到哪」 ── */}
      <div className="flex items-center gap-2">
        <MessageSquare className="h-3.5 w-3.5 flex-none text-muted-foreground" aria-hidden />
        <b className="text-[12.5px] font-semibold text-foreground">短信通知链路</b>
        <span className="rounded-full border border-border bg-card px-1.5 py-[1px] text-[10px] text-muted-foreground">
          自动 · 无需律师操作
        </span>
        <span aria-live="polite" className="ml-auto shrink-0 text-[11px] text-muted-foreground">
          {label}
        </span>
      </div>

      {/* ── 流水线：手机 → 链路 → 服务器（三列固定，永不换行） ── */}
      <div className="mt-2.5 grid grid-cols-[minmax(0,1fr)_64px_minmax(0,1fr)] items-center gap-2">
        {/* 手机 */}
        <div className="flex flex-col rounded-[12px] border border-border bg-card px-2.5 py-2 shadow-xs">
          <div className="flex items-center gap-1.5 text-[10px] text-muted-foreground">
            <Smartphone className="h-3 w-3" aria-hidden />
            短信息
            <span className="ml-auto rounded-full bg-status-red-bg px-[6px] py-[1px] text-[9.5px] font-medium text-status-red">
              1 条未读
            </span>
          </div>
          <div className="mt-1.5 rounded-[9px] rounded-tl-[3px] bg-secondary/70 px-2 py-1.5">
            <div className="text-[9.5px] text-muted-foreground">{sender}</div>
            <p className="mt-0.5 line-clamp-3 min-h-[4.65em] text-[10.5px] leading-[1.55] text-foreground">
              {textShown ? smsText : '正在接收…'}
            </p>
          </div>
          <div className="mt-1.5 flex items-center gap-1.5 text-[9.5px] text-muted-foreground">
            <span
              className={cn(
                'h-1.5 w-1.5 flex-none rounded-full',
                phase === 'phone' ? 'animate-pulse bg-status-blue' : 'bg-status-green',
              )}
            />
            {phase === 'phone' ? '机器人正在监听短信' : '已接收'}
          </div>
        </div>

        {/* 链路：一条横线 + 三个数据包；下方一句两行以内的短文案 */}
        <div className="flex flex-col items-center gap-1">
          <div className="relative h-5 w-full">
            <div className="absolute inset-x-0 top-1/2 h-[2px] -translate-y-1/2 rounded bg-border" />
            <div
              className="absolute left-0 top-1/2 h-[2px] -translate-y-1/2 rounded bg-status-blue transition-all duration-700 ease-out"
              style={{ width: phase === 'phone' ? '0%' : '100%' }}
            />
            {[0, 1, 2].map((i) => (
              <span
                key={i}
                className={cn(
                  'absolute top-1/2 h-1.5 w-1.5 -translate-y-1/2 rounded-full bg-status-blue transition-all duration-700 ease-out',
                  phase === 'phone' ? 'opacity-0' : 'opacity-100',
                )}
                style={{
                  left: phase === 'phone' ? '0%' : `${20 + i * 30}%`,
                  transitionDelay: `${i * 90}ms`,
                }}
              />
            ))}
          </div>
          <span className="text-center text-[9.5px] leading-[1.4] text-muted-foreground">
            {phase === 'phone' ? '转发中' : '自动转发'}
          </span>
        </div>

        {/* 服务器 */}
        <div
          className={cn(
            'flex items-center gap-2 rounded-[12px] border px-2.5 py-2 transition-colors',
            reachedServer ? 'border-status-green/45 bg-status-green-bg' : 'border-border bg-card',
          )}
        >
          <Server
            className={cn('h-4 w-4 flex-none', reachedServer ? 'text-status-green' : 'text-muted-foreground')}
            aria-hidden
          />
          <div className="min-w-0 flex-1">
            <div className="truncate text-[11.5px] font-medium text-foreground">法穿服务器</div>
            <div className="truncate text-[9.5px] text-muted-foreground">
              {phase === 'phone'
                ? '等待接收'
                : phase === 'forward'
                  ? '接收中…'
                  : phase === 'done'
                    ? `已处理 ${stages.length} 段`
                    : `已接收 · 解析 ${Math.min(stage + 1, stages.length)}/${stages.length}`}
            </div>
          </div>
          {phase === 'done' && <Check className="h-4 w-4 flex-none text-status-green" aria-hidden />}
        </div>
      </div>

      {/* ── 服务器里的五段：横向流水线（点 + 连接线），不是竖排清单 ── */}
      <ol
        className={cn(
          'mt-2.5 flex items-start transition-opacity duration-300',
          reachedServer ? 'opacity-100' : 'opacity-45',
        )}
      >
        {stages.map((label, i) => {
          const done = i < stage || phase === 'done'
          const active = !done && i === stage && phase === 'process'
          const last = i === stages.length - 1
          return (
            <li key={label} className={cn('flex min-w-0 items-start', last ? 'flex-none' : 'flex-1')}>
              <div className="flex w-[56px] shrink-0 flex-col items-center gap-1">
                <span
                  className={cn(
                    'flex h-[15px] w-[15px] flex-none items-center justify-center rounded-full border transition-colors',
                    done
                      ? 'border-status-green bg-status-green text-white'
                      : active
                        ? 'border-status-blue bg-status-blue text-white ring-2 ring-status-blue/25'
                        : 'border-border bg-card',
                  )}
                >
                  {done ? <Check className="h-2.5 w-2.5" aria-hidden /> : null}
                </span>
                <span
                  className={cn(
                    'whitespace-nowrap text-[10.5px] leading-none',
                    active ? 'font-medium text-status-blue' : done ? 'text-foreground' : 'text-muted-foreground',
                  )}
                >
                  {label}
                </span>
              </div>
              {last ? null : (
                <span className="relative mt-[7px] h-[2px] flex-1 overflow-hidden rounded bg-border">
                  <span
                    className={cn(
                      'absolute inset-y-0 left-0 rounded bg-status-green transition-all duration-500 ease-out',
                      done ? 'w-full' : 'w-0',
                    )}
                  />
                </span>
              )}
            </li>
          )
        })}
      </ol>

      {phase === 'done' ? null : (
        <p className="mt-2 text-[10.5px] leading-[1.5] text-muted-foreground">
          演完后这里会列出机器人已按案件规范重命名、并归位好的文书。
        </p>
      )}
    </section>
  )
}
