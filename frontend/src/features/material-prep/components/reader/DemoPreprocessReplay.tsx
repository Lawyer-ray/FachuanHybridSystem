/**
 * 诉讼线演示：在**真实三栏阅读器**内原地演练「乱序扫描件入库 → 点击自动分段 →
 * 歪页自动纠偏旋正 → 双引擎切分/重命名/转 Markdown → 行级分歧复核」。
 *
 * 边界：
 * - 仅在 URL 带 `?demoFlow=preprocess` 时挂载；正常办案路径零渲染、零副作用；
 * - 歪页预演只改内存里的 `draft.pageRot`（不触发持久化保存），确保演示完不污染草稿；
 * - 展示全部复用真实 Reader 三栏（左栏 33 段、中栏 45 页真 PDF 与双引擎框、右栏真 Markdown 与采纳按钮）。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { CheckCircle2, FileScan, RotateCcw, RotateCw, Sparkles, SplitSquareHorizontal, X } from 'lucide-react'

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
  const [running, setRunning] = useState(false)
  const timersRef = useRef<number[]>([])
  const callbacksRef = useRef({ onFocusSeg, onOpenEngineDisagreements, onOpenMeta })
  useEffect(() => {
    callbacksRef.current = { onFocusSeg, onOpenEngineDisagreements, onOpenMeta }
  }, [onFocusSeg, onOpenEngineDisagreements, onOpenMeta])

  const clearTimers = useCallback(() => {
    for (const id of timersRef.current) window.clearTimeout(id)
    timersRef.current = []
  }, [])

  const runSequence = useCallback(() => {
    clearTimers()
    setRunning(true)
    setPhase('raw')
    callbacksRef.current.onFocusSeg(0)
    // 1) 先呈现歪页扫描件原始态（仅前端内存可视化，不落库）
    setVisualRotation(DEMO_SKEWED_ROT)

    // 2) 1.5s 后触发「双引擎自动分段 + 歪页纠偏旋正」
    const t1 = window.setTimeout(() => {
      setPhase('deskew')
      setVisualRotation(undefined)
    }, 1_500)

    // 3) 3.1s 后展示「自动切割 15 类 33 份 + 重命名 + 转 Markdown」
    const t2 = window.setTimeout(() => {
      setPhase('split')
      callbacksRef.current.onOpenMeta()
    }, 3_100)

    // 4) 4.9s 后自动定位到 P33 双引擎分歧（真实 PDF 里 386,000 的对账行在 P33，不是 P29），
    //    激活真实红/绿框与右栏「采用」按钮
    const t3 = window.setTimeout(() => {
      setPhase('review')
      setRunning(false)
      callbacksRef.current.onOpenEngineDisagreements()
    }, 4_900)

    timersRef.current = [t1, t2, t3]
  }, [clearTimers])

  useEffect(() => {
    runSequence()
    return () => {
      clearTimers()
      setVisualRotation(undefined)
    }
  }, [clearTimers, runSequence])

  if (!visible) return null

  const currentIdx = PHASES.findIndex((p) => p.key === phase)
  const current = PHASES[currentIdx] ?? PHASES[0]!

  return (
    <div
      role="status"
      aria-label="预处理自动分段演练进度"
      className="flex flex-wrap items-center gap-2.5 border-b border-border bg-secondary/55 px-4 py-2 text-[12px]"
    >
      <div className="flex items-center gap-1.5 font-semibold text-foreground">
        {phase === 'raw' && <FileScan className="size-4 text-status-amber" />}
        {phase === 'deskew' && <RotateCw className="size-4 animate-spin text-status-blue" />}
        {phase === 'split' && <SplitSquareHorizontal className="size-4 text-status-blue" />}
        {phase === 'review' && <CheckCircle2 className="size-4 text-status-green" />}
        <span>{current.label}</span>
      </div>

      {/* 四步微型进度胶囊 */}
      <div className="hidden items-center gap-1 md:flex">
        {PHASES.map((item, idx) => {
          const done = idx < currentIdx || (phase === 'review' && idx === currentIdx)
          const active = idx === currentIdx && phase !== 'review'
          return (
            <span
              key={item.key}
              className={cn(
                'rounded-full px-2 py-0.5 text-[10.5px] font-medium transition-colors',
                done && 'bg-status-green-bg text-status-green',
                active && 'bg-foreground text-background',
                !done && !active && 'bg-background text-muted-foreground',
              )}
            >
              {item.step} {item.label.slice(0, 6)}
            </span>
          )
        })}
      </div>

      <span className="min-w-0 flex-1 truncate text-[11.5px] text-muted-foreground">{current.desc}</span>

      <div className="ml-auto flex shrink-0 items-center gap-1.5">
        {phase === 'raw' ? (
          <button
            type="button"
            onClick={() => {
              clearTimers()
              setPhase('deskew')
              setVisualRotation(undefined)
              const t1 = window.setTimeout(() => {
                setPhase('split')
                onOpenMeta()
              }, 1_100)
              const t2 = window.setTimeout(() => {
                setPhase('review')
                setRunning(false)
                onOpenEngineDisagreements()
              }, 2_400)
              timersRef.current = [t1, t2]
            }}
            className="inline-flex items-center gap-1 rounded-[7px] bg-foreground px-2.5 py-1 text-[11px] font-semibold text-background hover:opacity-90"
          >
            <Sparkles className="size-3" />
            立即自动分段
          </button>
        ) : (
          <>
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
              disabled={running}
              className="inline-flex items-center gap-1 rounded-[7px] border border-border bg-background px-2 py-1 text-[11px] text-muted-foreground hover:text-foreground disabled:opacity-50"
            >
              <RotateCcw className="size-3" />
              重播
            </button>
          </>
        )}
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
