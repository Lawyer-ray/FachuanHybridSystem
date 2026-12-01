/**
 * 诉讼线演示控制台（20 步单屏镜像 step 引擎 + 三档模式切换）。
 *
 * 三档模式（交接说明 §6）：
 * - `step`（默认）：主持人点一下 / 敲空格 = 机器走一步（全 20 步，跨控制台与真页面）；
 * - `auto`：机器自动推进，**仅限控制台内**（帧 / mock / 跳板），遇到 `goto` 真页面自动暂停交回主持人；
 * - `live`：跳转 `/demo/live` 终态展厅自由点击，激活软闸门。
 *
 * 快捷键：`空格`=下一步（空格模式开）、`←/→`=上/下一步、`A`=auto、`L`=live、`Esc`=回 step。
 */

import { useCallback, useEffect, useRef, useState } from 'react'

import { ArrowUpRight, ChevronLeft, ChevronRight, Compass, ExternalLink, Pause, Play } from 'lucide-react'

import { cn } from '@/lib/utils'

import {
  DEFAULT_DEMO_CONTEXT,
  fetchDemoContext,
  fetchFinalArchivePdfUrl,
  runDemoActionWithFallback,
  type DemoContext,
  type DemoRunResult,
} from './demo-api'
import {
  DEMO_SPACE_ADVANCE_EVENT,
  getDemoStepIndex,
  setDemoMode,
  setDemoStepIndex,
  startTimerIfIdle,
} from './demo-mode'
import { SkipCard, StationBody } from './panels/StationPanels'
import { HS_YJ_PACK } from './packs/hs-yj'
import { DEMO_STEPS, resolveStepRoute, STATIONS, type DemoRunAction, type DemoStep, type Station } from './stations'

const PACK = HS_YJ_PACK
const ACTION_BADGE: Record<DemoStep['action'], string> = {
  goto: '真页面',
  reveal: '展示帧',
  run: '真执行',
  wait: '跳板',
}

function initialStepIndex(): number {
  if (typeof window !== 'undefined') {
    const raw = new URLSearchParams(window.location.search).get('step')
    if (raw !== null) {
      const parsed = Number.parseInt(raw, 10)
      if (Number.isFinite(parsed) && parsed >= 0 && parsed < DEMO_STEPS.length) return parsed
    }
  }
  return Math.min(getDemoStepIndex(), DEMO_STEPS.length - 1)
}

function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  return target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT' || target.isContentEditable
}

export function DemoConsolePage() {
  const [stepIdx, setStepIdx] = useState<number>(initialStepIndex)
  const [autoPlay, setAutoPlay] = useState(false)
  const [autoNote, setAutoNote] = useState<string | null>(null)
  const [ctx, setCtx] = useState<DemoContext>(DEFAULT_DEMO_CONTEXT)
  const [runningAction, setRunningAction] = useState<DemoRunAction | null>(null)
  const [runResults, setRunResults] = useState<Partial<Record<DemoRunAction, DemoRunResult>>>({})
  const [finalPdfUrl, setFinalPdfUrl] = useState<string | null>(null)
  const pdfUrlRef = useRef<string | null>(null)
  const autoRanStepRef = useRef<string | null>(null)

  const currentStep = DEMO_STEPS[stepIdx] ?? DEMO_STEPS[0]!
  const currentStation = STATIONS.find((s) => s.id === currentStep.stationId) ?? STATIONS[0]!

  useEffect(() => {
    setDemoMode('step')
    setDemoStepIndex(stepIdx)
  }, [stepIdx])

  useEffect(() => {
    let alive = true
    void fetchDemoContext().then((data) => {
      if (alive) setCtx(data)
    })
    return () => {
      alive = false
    }
  }, [])

  // Step 19 自动预取真 Final 案卷 PDF blob URL
  useEffect(() => {
    if (currentStep.subview !== 'final-pdf' || pdfUrlRef.current) return
    let alive = true
    void fetchFinalArchivePdfUrl().then((url) => {
      if (!alive || !url) return
      pdfUrlRef.current = url
      setFinalPdfUrl(url)
    })
    return () => {
      alive = false
    }
  }, [currentStep.subview])

  useEffect(() => {
    return () => {
      if (pdfUrlRef.current) URL.revokeObjectURL(pdfUrlRef.current)
    }
  }, [])

  const resolveUrl = useCallback(
    (template: string) =>
      resolveStepRoute(template, {
        contractId: ctx.contract_id,
        caseId: ctx.case_id,
        packId: ctx.pack_message_id,
        courtSmsId: ctx.court_sms_id,
      }),
    [ctx],
  )

  const triggerRun = useCallback(async (action: DemoRunAction) => {
    setRunningAction(action)
    const res = await runDemoActionWithFallback(action)
    setRunResults((prev) => ({ ...prev, [action]: res }))
    setRunningAction(null)
    return res
  }, [])

  // 从真实业务页按空格回到 `/demo/litigation?step=N` 的 run 步骤时自动触发后端演示动作
  useEffect(() => {
    if (currentStep.action !== 'run' || !currentStep.runAction) return
    if (autoRanStepRef.current === currentStep.id) return
    autoRanStepRef.current = currentStep.id
    void (async () => {
      if (currentStep.id === 'oa-contract-filing') {
        await triggerRun('generate_contract')
      }
      await triggerRun(currentStep.runAction!)
    })()
  }, [currentStep.action, currentStep.id, currentStep.runAction, triggerRun])

  const executeStep = useCallback(
    async (targetIdx: number, opts?: { stayInConsole?: boolean }) => {
      const clamped = Math.max(0, Math.min(DEMO_STEPS.length - 1, targetIdx))
      const step = DEMO_STEPS[clamped]
      if (!step) return
      startTimerIfIdle()
      setStepIdx(clamped)
      setDemoStepIndex(clamped)
      setAutoNote(null)

      if (step.action === 'goto' && step.routeTemplate && !opts?.stayInConsole) {
        setAutoPlay(false)
        setDemoMode('step')
        window.location.assign(resolveUrl(step.routeTemplate))
        return
      }
      if (step.action === 'run' && step.runAction) {
        autoRanStepRef.current = step.id
        if (step.id === 'oa-contract-filing') {
          await triggerRun('generate_contract')
        }
        await triggerRun(step.runAction)
      }
    },
    [resolveUrl, triggerRun],
  )

  const goNext = useCallback(() => {
    if (stepIdx >= DEMO_STEPS.length - 1) return
    void executeStep(stepIdx + 1)
  }, [executeStep, stepIdx])

  const goPrev = useCallback(() => {
    if (stepIdx <= 0) return
    void executeStep(stepIdx - 1, { stayInConsole: true })
  }, [executeStep, stepIdx])

  // auto 模式：只在控制台内自动播放；遇到 goto 真页面自动暂停交还主持人
  useEffect(() => {
    if (!autoPlay) return
    const nextStep = DEMO_STEPS[stepIdx + 1]
    if (!nextStep) {
      setAutoPlay(false)
      return
    }
    if (nextStep.action === 'goto') {
      setAutoPlay(false)
      setAutoNote(`下一步（第 ${nextStep.stepNo} 步 · ${nextStep.title}）为真页面，auto 已自动暂停，按空格进入真页面`)
      return
    }
    const timer = window.setTimeout(() => {
      void executeStep(stepIdx + 1)
    }, 3_200)
    return () => window.clearTimeout(timer)
  }, [autoPlay, executeStep, stepIdx])

  // 监听来自全局 4:50 倒计时组件的「空格推进」事件
  useEffect(() => {
    const onSpaceAdvance = () => goNext()
    window.addEventListener(DEMO_SPACE_ADVANCE_EVENT, onSpaceAdvance)
    return () => window.removeEventListener(DEMO_SPACE_ADVANCE_EVENT, onSpaceAdvance)
  }, [goNext])

  // 快捷键：← / → / A / L / Esc
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.metaKey || event.ctrlKey || event.altKey) return
      if (isTypingTarget(event.target)) return
      if (event.key === 'ArrowRight') {
        event.preventDefault()
        goNext()
      } else if (event.key === 'ArrowLeft') {
        event.preventDefault()
        goPrev()
      } else if (event.key === 'a' || event.key === 'A') {
        event.preventDefault()
        setAutoPlay((v) => !v)
      } else if (event.key === 'l' || event.key === 'L') {
        event.preventDefault()
        setDemoMode('live')
        window.location.assign('/demo/live')
      } else if (event.key === 'Escape') {
        setAutoPlay(false)
        setDemoMode('step')
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [goNext, goPrev])

  const openFinalPdf = async () => {
    const url = pdfUrlRef.current ?? (await fetchFinalArchivePdfUrl())
    if (!url) return
    pdfUrlRef.current = url
    setFinalPdfUrl(url)
    window.open(url, '_blank', 'noopener,noreferrer')
  }

  const jumpToStation = (station: Station) => {
    const foundIdx = DEMO_STEPS.findIndex((s) => s.stationId === station.id)
    if (foundIdx >= 0) void executeStep(foundIdx, { stayInConsole: true })
  }

  const directHref = currentStep.routeTemplate
    ? resolveUrl(currentStep.routeTemplate)
    : currentStation.path
      ? resolveUrl(currentStation.path.replace('/1', currentStation.id === 'prep' ? '/{packId}' : currentStation.id === 'court' ? '/{caseId}' : '/{contractId}'))
      : currentStation.id === 'project'
        ? '/'
        : null

  return (
    <div className="min-h-screen bg-secondary/30 pb-20">
      <header className="border-b border-border bg-background">
        <div className="h-[3px] w-full bg-secondary">
          <div
            className="h-full bg-foreground transition-all duration-300"
            style={{ width: `${Math.round((currentStep.stepNo / DEMO_STEPS.length) * 100)}%` }}
          />
        </div>
        <div className="mx-auto flex w-[min(1380px,96vw)] flex-wrap items-center gap-2.5 py-2.5">
          <div className="grid size-7 place-items-center rounded-[7px] bg-foreground text-[11px] font-bold text-background">法</div>
          <div className="min-w-0">
            <div className="truncate text-[13.5px] font-semibold leading-tight">{PACK.title}</div>
            <div className="truncate text-[10.5px] leading-tight text-muted-foreground">
              {PACK.cause} · {PACK.court} · 标的 {PACK.amount.toLocaleString('zh-CN', { minimumFractionDigits: 2 })}
            </div>
          </div>

          <div className="ml-auto flex flex-wrap items-center gap-1.5 text-[11px]">
            <span className="rounded-full bg-secondary px-2.5 py-1 font-mono font-semibold text-foreground tabular-nums">
              第 {currentStep.stepNo} / {DEMO_STEPS.length} 步
            </span>
            <button
              type="button"
              onClick={() => setAutoPlay((v) => !v)}
              className={cn(
                'inline-flex items-center gap-1 rounded-full border px-2.5 py-1 font-medium transition-colors',
                autoPlay ? 'border-foreground bg-foreground text-background' : 'border-border text-muted-foreground hover:text-foreground',
              )}
            >
              {autoPlay ? <Pause className="size-3" /> : <Play className="size-3" />}
              {autoPlay ? 'Auto 运行中' : 'Auto 控制台'}
            </button>
            <button
              type="button"
              onClick={() => {
                setDemoMode('live')
                window.location.assign('/demo/live')
              }}
              className="inline-flex items-center gap-1 rounded-full border border-border px-2.5 py-1 font-medium text-muted-foreground hover:border-foreground/40 hover:text-foreground"
            >
              <Compass className="size-3" />
              Live 展厅 (L)
            </button>
            <a
              href="/demo-litigation/open-source.html"
              className="inline-flex items-center gap-1 rounded-full border border-border px-2.5 py-1 text-muted-foreground hover:text-foreground"
            >
              开源成果 <ArrowUpRight className="size-3" />
            </a>
          </div>
        </div>
      </header>

      <div className="mx-auto grid w-[min(1380px,96vw)] grid-cols-[232px_minmax(0,1fr)] gap-3 pt-3">
        <nav className="flex flex-col gap-1">
          {STATIONS.map((s) => {
            const stationSteps = DEMO_STEPS.filter((st) => st.stationId === s.id)
            const active = s.id === currentStation.id
            return (
              <div key={s.id} className={cn('rounded-[8px] transition-colors', active && 'bg-card shadow-xs ring-1 ring-border')}>
                <button
                  type="button"
                  onClick={() => jumpToStation(s)}
                  className={cn(
                    'flex w-full items-center gap-2 rounded-[8px] px-2.5 py-1.5 text-left text-[11.5px] transition-colors',
                    active ? 'bg-foreground text-background' : 'text-muted-foreground hover:bg-card hover:text-foreground',
                  )}
                >
                  <span className="truncate font-medium">{s.label}</span>
                  <span className={cn('ml-auto tabular-nums text-[10px]', active ? 'text-background/70' : 'text-muted-foreground/60')}>
                    {s.seconds}s
                  </span>
                </button>
                {active && stationSteps.length > 0 ? (
                  <div className="flex flex-col gap-0.5 px-1.5 py-1.5">
                    {stationSteps.map((st) => {
                      const isCur = st.stepNo === currentStep.stepNo
                      return (
                        <button
                          key={st.id}
                          type="button"
                          onClick={() => void executeStep(st.stepNo - 1)}
                          className={cn(
                            'flex items-center gap-1.5 rounded-[6px] px-2 py-1 text-left text-[10.5px] transition-colors',
                            isCur ? 'bg-secondary font-semibold text-foreground' : 'text-muted-foreground hover:bg-secondary/50 hover:text-foreground',
                          )}
                        >
                          <span className="font-mono text-[9.5px] opacity-70">{String(st.stepNo).padStart(2, '0')}</span>
                          <span className="truncate">{st.title}</span>
                          <span className="ml-auto shrink-0 rounded bg-background/80 px-1 text-[9px] text-muted-foreground">
                            {ACTION_BADGE[st.action]}
                          </span>
                        </button>
                      )
                    })}
                  </div>
                ) : null}
              </div>
            )
          })}
          <p className="mt-1 px-2 text-[10px] leading-relaxed text-muted-foreground">
            空格 / → 下一步 · ← 上一步 · A 自动 · L 展厅 · Esc 回单步
          </p>
        </nav>

        <main className="min-w-0">
          {autoNote ? (
            <div className="mb-2 rounded-[9px] border border-status-yellow bg-status-yellow-bg px-3 py-1.5 text-[11.5px] font-medium text-foreground">
              {autoNote}
            </div>
          ) : null}

          <div className="mb-2 flex flex-wrap items-center gap-2 rounded-[10px] border border-border bg-card px-3 py-2">
            <span className="rounded-full bg-foreground px-2 py-[1px] text-[10.5px] font-semibold text-background">
              {currentStation.label} · #{currentStep.stepNo}
            </span>
            <span className="text-[12px] font-semibold text-foreground">{currentStep.title}</span>
            <span className="hidden truncate text-[11.5px] text-muted-foreground xl:inline">「{currentStep.cue}」</span>

            <div className="ml-auto flex items-center gap-1.5">
              <button
                type="button"
                onClick={goPrev}
                disabled={stepIdx === 0}
                aria-label="上一步"
                className="grid size-7 place-items-center rounded-full border border-border text-muted-foreground hover:text-foreground disabled:opacity-35"
              >
                <ChevronLeft className="size-3.5" />
              </button>
              <button
                type="button"
                onClick={goNext}
                disabled={stepIdx >= DEMO_STEPS.length - 1}
                className="inline-flex items-center gap-1 rounded-full bg-foreground px-3 py-1 text-[11px] font-medium text-background hover:opacity-90 disabled:opacity-35"
              >
                下一步（空格）
                <ChevronRight className="size-3.5" />
              </button>
              {directHref ? (
                <a
                  href={directHref}
                  className={cn(
                    'inline-flex shrink-0 items-center gap-1 rounded-full px-2.5 py-1 text-[11px] font-medium transition-colors',
                    currentStep.action === 'goto'
                      ? 'bg-status-blue text-white hover:opacity-90'
                      : 'border border-border text-foreground hover:bg-secondary',
                  )}
                >
                  进入真实产品页 <ExternalLink className="size-3" />
                </a>
              ) : null}
            </div>
          </div>

          {currentStation.kind === 'skip' ? (
            <SkipCard station={currentStation} />
          ) : (
            <StationBody
              id={currentStation.id}
              subview={currentStep.subview}
              ctx={ctx}
              runningAction={runningAction}
              runResults={runResults}
              onTriggerRun={(action) => void triggerRun(action)}
              finalPdfUrl={finalPdfUrl}
              onOpenFinalPdf={() => void openFinalPdf()}
            />
          )}
        </main>
      </div>
    </div>
  )
}
