/**
 * 诉讼线演示控制台（17 步单屏镜像 step 引擎 + 三档模式切换）。
 *
 * 三档模式（交接说明 §6）：
 * - `step`（默认）：主持人点一下 / 敲空格 = 机器走一步（全 17 步，跨控制台与真页面）；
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
  DEMO_CONTEXT_MISSING_MESSAGE,
  fetchDemoContext,
  isDemoContextReady,
  runDemoActionWithFallback,
  type DemoContext,
  type DemoRunResult,
} from './demo-api'
import {
  DEMO_SPACE_ADVANCE_EVENT,
  getDemoStepIndex,
  setDemoMode,
  setDemoStepIndex,
  DEMO_ACT_NEXT_EVENT,
  getTimerStartedAt,
  startTimerIfIdle,
} from './demo-mode'
import { DemoDeckPage } from './DemoDeckPage'
import { DemoOpeningPanel } from './panels/DemoOpeningPanel'
import { useDemoFinalPdf } from './use-demo-final-pdf'
import { useDemoOpening } from './use-demo-opening'
import { SkipCard, StationBody } from './panels/StationPanels'
import { StationTrack } from './panels/StationTrack'
import { HS_YJ_PACK } from './packs/hs-yj'
import { DEMO_STEPS, resolveStepRoute, STATIONS, type DemoRunAction, type Station } from './stations'

const PACK = HS_YJ_PACK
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

function ConsoleInner() {
  const [stepIdx, setStepIdx] = useState<number>(initialStepIndex)
  const [autoPlay, setAutoPlay] = useState(false)
  const [autoNote, setAutoNote] = useState<string | null>(null)
  const [ctx, setCtx] = useState<DemoContext>(DEFAULT_DEMO_CONTEXT)
  // 取不到演示上下文时**必须显式报警**：回退占位 ID 会把「进入真页面」领到空包上
  const [ctxMissing, setCtxMissing] = useState(false)
  // 上下文是否已真正就绪（`ctx` 初值是占位（contract/case/pack = 1），不能拿它拼路由）
  const [ctxReady, setCtxReady] = useState(false)
  // 还没就绪就按了回车：先把目标步记下来，就绪后立刻执行——
  // 否则「按下没反应」或更糟：用占位 id 路由到 /projects/1 打 404（实测踩到过）。
  const pendingStepRef = useRef<number | null>(null)
  const [runningAction, setRunningAction] = useState<DemoRunAction | null>(null)
  const [runResults, setRunResults] = useState<Partial<Record<DemoRunAction, DemoRunResult>>>({})
  const autoRanStepRef = useRef<string | null>(null)

  const currentStep = DEMO_STEPS[stepIdx] ?? DEMO_STEPS[0]!
  const currentStation = STATIONS.find((s) => s.id === currentStep.stationId) ?? STATIONS[0]!
  const { finalPdfUrl, openFinalPdf } = useDemoFinalPdf(currentStep.subview)
  // 开场页按钮是两步：先起表（仍停在开场页），再进第一幕
  const [timerOn, setTimerOn] = useState(() => getTimerStartedAt() !== null)

  useEffect(() => {
    setDemoMode('step')
    setDemoStepIndex(stepIdx)
  }, [stepIdx])

  useEffect(() => {
    let alive = true
    void fetchDemoContext().then((data) => {
      if (!alive) return
      if (isDemoContextReady(data)) {
        setCtx(data)
        setCtxReady(true)
      } else {
        setCtxMissing(true)
      }
    })
    return () => {
      alive = false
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
      // 只有「要拼真实 id 的路由」才需要等上下文；纯控制台的步骤（subview / reveal /
      // run / 指向 /demo/litigation 的帧）不依赖它，照常推进——否则单测与离线彩排
      // 会在没有后端的情况下寸步难行。
      const needsIds = step.action === 'goto' && Boolean(step.routeTemplate?.includes('{'))
      if (needsIds && !ctxReady) {
        pendingStepRef.current = clamped
        return
      }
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
    [ctxReady, resolveUrl, triggerRun],
  )

  // 上下文就绪前按下的那一次回车，补执行
  useEffect(() => {
    if (!ctxReady) return
    const pending = pendingStepRef.current
    if (pending === null) return
    pendingStepRef.current = null
    void executeStep(pending)
  }, [ctxReady, executeStep])

  // 开场封面的「下一幕」= 与胶囊同一个动作（派事件给 actor 演 act 1），
  // 而不是翻控制台的步——屏幕上真正在演的动画归 actor 管。
  const { opening, startFromOpening, dismiss } = useDemoOpening(() => {
    window.dispatchEvent(new CustomEvent(DEMO_ACT_NEXT_EVENT))
  })

  // 演员每推进一步（胶囊或封面按钮都会派这个事件），封面就算过了——
  // 否则第 7 幕回到控制台时封面会重新出现，把 MCP 面板挡住。
  useEffect(() => {
    const onActNext = () => dismiss()
    window.addEventListener(DEMO_ACT_NEXT_EVENT, onActNext)
    return () => window.removeEventListener(DEMO_ACT_NEXT_EVENT, onActNext)
  }, [dismiss])

  const goNext = useCallback(() => {
    // 开场介绍还没过：这一次回车就是"开始第 1 幕"
    if (opening) {
      startFromOpening()
      return
    }
    if (stepIdx >= DEMO_STEPS.length - 1) return
    void executeStep(stepIdx + 1)
  }, [opening, startFromOpening, executeStep, stepIdx])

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

  // 监听来自全局 4:55 倒计时组件的「空格推进」事件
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
        <StationTrack
          stations={STATIONS}
          steps={DEMO_STEPS}
          currentStationId={currentStation.id}
          currentStepNo={currentStep.stepNo}
          onJumpStation={jumpToStation}
          onJumpStep={(stepNo) => void executeStep(stepNo)}
        />

        <main className="min-w-0">
          {ctxMissing ? (
            <div
              role="alert"
              className="mb-2 rounded-[9px] border border-status-red/40 bg-status-red-bg px-3 py-2 text-[11.5px] font-medium text-status-red"
            >
              {DEMO_CONTEXT_MISSING_MESSAGE}——「进入真页面」会打开空包，先补数据再演。
            </div>
          ) : null}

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

          {opening ? (
            <DemoOpeningPanel
              caseName={HS_YJ_PACK.title}
              targetAmount={HS_YJ_PACK.amount.toLocaleString('zh-CN', { minimumFractionDigits: 2 })}
              courtName={HS_YJ_PACK.court}
              started={timerOn}
              onStartTimer={() => { startTimerIfIdle(); setTimerOn(true) }}
              onStart={startFromOpening}
            />
          ) : currentStation.kind === 'skip' ? (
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

/**
 * 控制台入口：默认是 16 步讲台；带 `?deck=1` 时**同一个路由**渲染放映单。
 *
 * 为什么不给放映单单独开一条路由：单独那条 `/demo/litigation/deck` 实测**时灵时不灵**
 * （旧 bundle 里没有这条路由 → 命中兜底跳到首页，且不报错）。放映单是现场第一个打开的
 * 页面，绝不能有这种不确定性。挂到控制台这条**已经跑了整场演示**的路由下，用参数分流，
 * 就绕开了新路由的所有不确定性。
 */
export function DemoConsolePage() {
  // 直接读 window.location，不用 useSearchParams：控制台在既有 DOM 测试里是裸 render（没有
  // Router 上下文），用 hook 会让那一整组用例直接抛错。参数只在挂载时读一次就够了。
  const deckView =
    typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('deck') === '1'
  if (deckView) return <DemoDeckPage />
  return <ConsoleInner />
}
