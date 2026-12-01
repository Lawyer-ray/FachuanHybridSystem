/**
 * 诉讼线演示：在**真实三栏阅读器**内原地演练「乱序扫描件入库 → 点击自动分段 →
 * 歪页自动纠偏旋正 → 双引擎切分/重命名/转 Markdown → 行级分歧复核」。
 *
 * ## 节奏为什么定这么慢（4.5s / 6s / 8s）
 *
 * 第一版按 1.5s 一帧推进，主持人刚说到「客户发来 45 页」画面已经跳到「自动分段」了——
 * 观众看的是幻灯片翻页，不是机器在干活。台词是固定的四句，每句都要站住：
 * 「收到 45 页歪页」（4.5s）→「双引擎判朝向、把两页旋正」（6s）→「切 15 类 33 份、
 * 重命名、转 Markdown」（8s）→ 停在行级分歧上等你自己往下讲。
 * 合计约 18.5s，落在第 1 站 34s 的讲解预算里，还剩十几秒给对话框与过渡。
 *
 * ## 为什么还要暂停 / 点胶囊跳转
 *
 * 现场语速不会和定时器一致：讲慢了要能**按住**，讲快了要能**跳**。所以：
 * - 「暂停」把倒计时冻在当前帧，再点继续时**接着剩余时长走**（不是从头来）；
 * - 四个阶段胶囊可点，直接跳到那一帧并暂停——回看某一步不用整段重播；
 * - 条上常显「还剩 Ns」，主持人随时知道还有多久会自己走。
 *
 * 边界：
 * - 仅在 URL 带 `?demoFlow=preprocess` 时挂载；正常办案路径零渲染、零副作用；
 * - 歪页预演只改内存里的 `draft.pageRot`（不触发持久化保存），确保演示完不污染草稿；
 * - 展示全部复用真实 Reader 三栏（左栏 33 段、中栏 45 页真 PDF 与双引擎框、右栏真 Markdown 与采纳按钮）。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { CheckCircle2, FileScan, Pause, Play, RotateCcw, RotateCw, Sparkles, SplitSquareHorizontal, X } from 'lucide-react'

import { cn } from '@/lib/utils'
import { useReader } from '../../store'
import type { PageRotMap } from '../../types'

type ReplayPhase = 'raw' | 'deskew' | 'split' | 'review'

const PHASES: ReadonlyArray<{ key: ReplayPhase; step: string; label: string; desc: string }> = [
  {
    key: 'raw',
    step: '1/4',
    label: '收到 45 页乱序扫描件',
    desc: '客户发来默认命名扫描包（IMG_20261124_0001.pdf），含横置/倒置歪页，待自动分段',
  },
  {
    key: 'deskew',
    step: '2/4',
    label: '双引擎纠偏旋正',
    desc: 'MinerU + PaddleOCR-VL 检测版面朝向：第 1 页（90°→0°）、第 29 页（180°→0°）已自动旋正',
  },
  {
    key: 'split',
    step: '3/4',
    label: '自动分段 · 重命名 · 转 Markdown',
    desc: '45 页无缝切分为 15 类 33 份规范命名材料，同步生成带页/行坐标的 Markdown 正文',
  },
  {
    key: 'review',
    step: '4/4',
    label: '行级分歧人工复核',
    desc: '已定位第 33 页双引擎金额分歧（386,000 vs 368,000），可直接在右栏点击「采用」或修改确认',
  },
]

const ORDER: ReplayPhase[] = PHASES.map((p) => p.key)

/**
 * 每帧停留多久。`null` = 终点，停住等主持人自己往下讲（不自动走）。
 *
 * 数字不是拍的：一句台词按正常语速 4–5 字/秒，加上观众读右栏那一行说明的时间。
 */
const PHASE_MS: Record<ReplayPhase, number | null> = {
  raw: 4_500,
  deskew: 6_000,
  split: 8_000,
  review: null,
}

const DEMO_SKEWED_ROT: PageRotMap = {
  '0:1': 90,
  '0:2': 270,
  '0:29': 180,
}

function setVisualRotation(rot: PageRotMap | undefined) {
  useReader.setState((s) => {
    if (!s.draft) return s
    return {
      draft: {
        ...s.draft,
        pageRot: rot,
      },
    }
  })
}

export function DemoPreprocessReplay({
  onFocusSeg,
  onOpenEngineDisagreements,
  onOpenMeta,
}: {
  onFocusSeg: (si: number) => void
  onOpenEngineDisagreements: () => void
  onOpenMeta: () => void
}) {
  const [visible, setVisible] = useState(true)
  const [phase, setPhase] = useState<ReplayPhase>('raw')
  const [playing, setPlaying] = useState(true)
  /** 当前帧还剩多少毫秒会自己走；null = 终点或已暂停 */
  const [remainMs, setRemainMs] = useState<number | null>(null)

  const timerRef = useRef<number | null>(null)
  const tickRef = useRef<number | null>(null)
  const playingRef = useRef(true)
  const remainRef = useRef<number | null>(null)
  const callbacksRef = useRef({ onFocusSeg, onOpenEngineDisagreements, onOpenMeta })

  useEffect(() => {
    callbacksRef.current = { onFocusSeg, onOpenEngineDisagreements, onOpenMeta }
  }, [onFocusSeg, onOpenEngineDisagreements, onOpenMeta])

  const clearTimers = useCallback(() => {
    if (timerRef.current !== null) window.clearTimeout(timerRef.current)
    if (tickRef.current !== null) window.clearInterval(tickRef.current)
    timerRef.current = null
    tickRef.current = null
  }, [])

  /** 每帧的副作用：换帧只做这一帧该做的事，回看时才不会串味 */
  const applySideEffects = useCallback((p: ReplayPhase) => {
    if (p === 'raw') {
      setVisualRotation(DEMO_SKEWED_ROT)
      callbacksRef.current.onFocusSeg(0)
      return
    }
    // 其余三帧都不需要歪页了；split 还要把右栏切到 Markdown
    setVisualRotation(undefined)
    if (p === 'split') callbacksRef.current.onOpenMeta()
    if (p === 'review') callbacksRef.current.onOpenEngineDisagreements()
  }, [])

  /**
   * 跳到某一帧，并按「是否在播」决定要不要排下一步。
   *
   * `resumeFromMs` 只在「继续」时传入：暂停后继续要接着剩余时长走，
   * 否则每按一次暂停就白送主持人一整个停留时长。
   */
  const goTo = useCallback(
    (p: ReplayPhase, resumeFromMs?: number) => {
      clearTimers()
      setPhase(p)
      applySideEffects(p)

      if (!playingRef.current) {
        remainRef.current = null
        setRemainMs(null)
        return
      }
      const full = PHASE_MS[p]
      if (full == null) {
        // 终点帧：停住，不自动走
        remainRef.current = null
        setRemainMs(null)
        return
      }
      const ms = resumeFromMs ?? full
      remainRef.current = ms
      setRemainMs(ms)
      timerRef.current = window.setTimeout(() => {
        const next = ORDER[ORDER.indexOf(p) + 1]
        if (next) goTo(next)
      }, ms)
      tickRef.current = window.setInterval(() => {
        const left = Math.max(0, (remainRef.current ?? 0) - 250)
        remainRef.current = left
        setRemainMs(left)
      }, 250)
    },
    [applySideEffects, clearTimers],
  )

  /** 从第一帧重播 */
  const runSequence = useCallback(() => {
    playingRef.current = true
    setPlaying(true)
    goTo('raw')
  }, [goTo])

  useEffect(() => {
    runSequence()
    return () => {
      clearTimers()
      setVisualRotation(undefined)
    }
  }, [clearTimers, runSequence])

  const togglePlaying = useCallback(() => {
    const next = !playingRef.current
    playingRef.current = next
    setPlaying(next)
    if (next) {
      // 继续：接着当前帧**剩余**的时间走（remainRef 在暂停时保留着）；
      // 没有剩余（比如刚好暂停在 0）就按整帧重新计时
      goTo(phase, remainRef.current ?? undefined)
    } else {
      clearTimers()
      setRemainMs(null)
    }
  }, [clearTimers, goTo, phase])

  /** 点胶囊：跳到那一帧并暂停——回看某一步时主持人自己掌握节奏 */
  const jumpTo = useCallback(
    (target: ReplayPhase) => {
      playingRef.current = false
      setPlaying(false)
      goTo(target)
    },
    [goTo],
  )

  if (!visible) return null

  const currentIdx = PHASES.findIndex((p) => p.key === phase)
  const current = PHASES[currentIdx] ?? PHASES[0]!
  const isTerminal = PHASE_MS[phase] == null

  return (
    <div
      role="status"
      aria-label="预处理自动分段演练进度"
      className="flex flex-wrap items-center gap-2.5 border-b border-border bg-secondary/55 px-4 py-2 text-[12px]"
    >
      <div className="flex items-center gap-1.5 font-semibold text-foreground">
        {phase === 'raw' && <FileScan className="size-4 text-status-amber" />}
        {phase === 'deskew' && <RotateCw className={cn('size-4 text-status-blue', playing && 'animate-spin')} />}
        {phase === 'split' && <SplitSquareHorizontal className="size-4 text-status-blue" />}
        {phase === 'review' && <CheckCircle2 className="size-4 text-status-green" />}
        <span>{current.label}</span>
      </div>

      {/* 四步微型进度胶囊：可点回看（点了就暂停） */}
      <div className="hidden items-center gap-1 md:flex">
        {PHASES.map((item, idx) => {
          const done = idx < currentIdx || (phase === 'review' && idx === currentIdx)
          const active = idx === currentIdx && phase !== 'review'
          return (
            <button
              key={item.key}
              type="button"
              onClick={() => jumpTo(item.key)}
              aria-label={`回到 ${item.step} ${item.label}`}
              className={cn(
                'rounded-full px-2 py-0.5 text-[10.5px] font-medium transition-colors',
                done && 'bg-status-green-bg text-status-green hover:brightness-95',
                active && 'bg-foreground text-background',
                !done && !active && 'bg-background text-muted-foreground hover:text-foreground',
              )}
            >
              {item.step} {item.label.slice(0, 6)}
            </button>
          )
        })}
      </div>

      <span className="min-w-0 flex-1 truncate text-[11.5px] text-muted-foreground">{current.desc}</span>

      <div className="ml-auto flex shrink-0 items-center gap-1.5">
        {/* 还剩多久会自己走：主持人最怕的就是「说到一半它跑了」 */}
        {!isTerminal && playing && remainMs !== null ? (
          <span className="font-mono text-[10.5px] tabular-nums text-muted-foreground">{Math.ceil(remainMs / 1000)}s</span>
        ) : null}

        {phase === 'raw' ? (
          <button
            type="button"
            onClick={() => {
              playingRef.current = true
              setPlaying(true)
              goTo('deskew')
            }}
            className="inline-flex items-center gap-1 rounded-[7px] bg-foreground px-2.5 py-1 text-[11px] font-semibold text-background hover:opacity-90"
          >
            <Sparkles className="size-3" />
            立即自动分段
          </button>
        ) : null}

        {!isTerminal ? (
          <button
            type="button"
            onClick={togglePlaying}
            aria-label={playing ? '暂停自动演练' : '继续自动演练'}
            className="inline-flex items-center gap-1 rounded-[7px] border border-border bg-background px-2 py-1 text-[11px] font-medium text-foreground hover:bg-secondary"
          >
            {playing ? <Pause className="size-3" /> : <Play className="size-3" />}
            {playing ? '暂停' : '继续'}
          </button>
        ) : null}

        <button
          type="button"
          onClick={onOpenEngineDisagreements}
          className="rounded-[7px] border border-border bg-background px-2.5 py-1 text-[11px] font-medium text-foreground hover:bg-secondary"
        >
          定位 P33 分歧
        </button>
        <button
          type="button"
          onClick={runSequence}
          className="inline-flex items-center gap-1 rounded-[7px] border border-border bg-background px-2 py-1 text-[11px] text-muted-foreground hover:text-foreground"
        >
          <RotateCcw className="size-3" />
          重播
        </button>
        <button
          type="button"
          onClick={() => {
            clearTimers()
            setVisualRotation(undefined)
            setVisible(false)
          }}
          aria-label="关闭预处理演练条"
          className="grid size-6 place-items-center rounded-[6px] text-muted-foreground hover:bg-background hover:text-foreground"
        >
          <X className="size-3.5" />
        </button>
      </div>
    </div>
  )
}
