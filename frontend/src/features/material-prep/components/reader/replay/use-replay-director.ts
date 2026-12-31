import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { toast } from 'sonner'
import type { DraftState, EngineDisagreement } from '../../../types'
import { useRunInfo } from '../use-run-info'
import { emitMilestoneEffects, evaluateReplayFrame, type ReplayRuntimeState } from './replay-frame'
import { projectDraftAt, type ReplayMilestone } from './replay-projection'
import { canReplayAutoSplit, compileReplayScript, type ReplayBgmStyle, type ReplayScript } from './replay-script'
import { ReplaySoundEngine } from './replay-sound'
import type { ReplayBotSlot } from './ReplayDock'
import type {
  ActiveBotTarget,
  ReplayStageProps,
  StageCalloutState,
  StageProjectile,
  StageShockwave,
} from './ReplayStageOverlay'

const INITIAL_MILESTONE: ReplayMilestone = {
  scanCount: 0,
  disagreeStationIdx: -1,
  cutCount: 0,
  partyCount: 0,
  wholeConfirmed: false,
}

function buildBotSlots(script: ReplayScript): ReplayBotSlot[] {
  const slots: ReplayBotSlot[] = script.engines.map((e) => ({
    key: e.key,
    callsign: e.callsign,
    color: e.color,
  }))
  if (script.hasDisagreements) slots.push({ key: 'spark', callsign: '分歧质检官', color: '#ef4444' })
  if (script.isPdfPack) slots.push({ key: 'blade', callsign: script.hasCuts ? '边界裁切师' : '连页核验官', color: '#7c3aed' })
  if (script.partySteps.length > 0) slots.push({ key: 'trace', callsign: '当事人溯源', color: '#2563eb' })
  return slots
}

/**
 * 多机器人识别过程回放导演 Hook：
 * - 严格只读投影（冻结 realDraft 为剧本真源，绝不调 store.update 写库）
 * - 默认 0.5x 沉浸慢节奏、默认关闭背景音乐（bgmStyle='off'）、播放器默认隐藏（hudOpen=false）
 * - 机器人移动至下方页面时自动跟焦滚动 flowWrapEl（用户手动滚轮礼貌让权 2.6s）
 */
export function useReplayDirector(params: {
  draft: DraftState | null
  flowWrapEl: HTMLDivElement | null
  maxColsAllowed: number
}) {
  const { draft, flowWrapEl, maxColsAllowed } = params
  const jobId = draft?.segs.find((s) => s.splitRef)?.splitRef?.jobId
  const runInfo = useRunInfo(jobId)
  const canReplay = canReplayAutoSplit(draft)

  const [active, setActive] = useState(false)
  const [frozenDraft, setFrozenDraft] = useState<DraftState | null>(null)
  const [script, setScript] = useState<ReplayScript | null>(null)
  const [milestone, setMilestone] = useState<ReplayMilestone>(INITIAL_MILESTONE)
  const [progress, setProgress] = useState(0)
  const [stepTag, setStepTag] = useState('STEP 1')
  const [stepDesc, setStepDesc] = useState('时光倒带 · 恢复未分段初始状态')
  const [activeActIdx, setActiveActIdx] = useState(0)
  const [activeDockKeys, setActiveDockKeys] = useState<string[]>([])
  const [bootedCount, setBootedCount] = useState(0)
  const [callout, setCallout] = useState<StageCalloutState | null>(null)
  const [showFinale, setShowFinale] = useState(false)
  const [engineFocus, setEngineFocus] = useState<EngineDisagreement | null>(null)

  // 用户偏好：默认 0.5x、默认无背景音（可自由开启）、播放器默认隐藏（可手动打开）
  const [hudOpen, setHudOpen] = useState(false)
  const [paused, setPaused] = useState(false)
  const [speed, setSpeed] = useState(0.5)
  const [bgmStyle, setBgmStyle] = useState<ReplayBgmStyle>('off')
  const [autoFollow, setAutoFollow] = useState(true)
  const [sfxOn, setSfxOn] = useState(true)
  const [volumePct, setVolumePct] = useState(135)

  const soundRef = useRef<ReplaySoundEngine | null>(null)
  const botTargetsRef = useRef<Map<string, ActiveBotTarget>>(new Map())
  const projectilesRef = useRef<StageProjectile[]>([])
  const shockwavesRef = useRef<StageShockwave[]>([])
  const rewindTopRef = useRef<number | null>(null)
  // 缓存上次提交到 React 的轻量 UI 快照：仅在真正变化时触发 setState，
  // 彻底消除 60fps 全树重渲染引发的闪烁与卡顿。
  const uiCacheRef = useRef({
    pct: -1,
    stepTag: '',
    stepDesc: '',
    activeActIdx: -1,
    dockKeySig: '',
    bootedCount: -1,
    calloutSig: '',
    engineFocus: null as EngineDisagreement | null,
  })

  const runtimeRef = useRef<ReplayRuntimeState>({
    t: 0,
    lastTs: 0,
    paused: false,
    speed: 0.5,
    autoFollow: true,
    hudOpen: false,
    bootedSlots: 0,
    lastScannedPageKey: '',
    lastScanCount: -1,
    lastDisIdx: -1,
    lastCutCount: -1,
    lastPartyCount: -1,
    lastWholeConfirmed: false,
    preCutIdx: -1,
    weldPlayed: false,
    finalePlayed: false,
    userWheelUntil: 0,
  })

  useEffect(() => {
    runtimeRef.current.paused = paused
  }, [paused])
  useEffect(() => {
    runtimeRef.current.speed = speed
  }, [speed])
  useEffect(() => {
    runtimeRef.current.autoFollow = autoFollow
  }, [autoFollow])
  useEffect(() => {
    runtimeRef.current.hudOpen = hudOpen
  }, [hudOpen])

  useEffect(() => {
    if (!flowWrapEl || !active) return
    const onWheel = () => {
      runtimeRef.current.userWheelUntil = performance.now() + 2600
    }
    flowWrapEl.addEventListener('wheel', onWheel, { passive: true })
    return () => flowWrapEl.removeEventListener('wheel', onWheel)
  }, [flowWrapEl, active])

  useEffect(() => {
    return () => {
      soundRef.current?.dispose()
      soundRef.current = null
    }
  }, [])

  const getSound = useCallback(() => {
    if (!soundRef.current) {
      soundRef.current = new ReplaySoundEngine()
      soundRef.current.setEnabled(sfxOn)
      soundRef.current.setVolume(volumePct / 100)
      soundRef.current.setBgmStyle(bgmStyle, false)
    }
    return soundRef.current
  }, [sfxOn, volumePct, bgmStyle])

  const stopReplay = useCallback(
    (silent = false) => {
      soundRef.current?.stopBgm()
      setActive(false)
      setPaused(false)
      setFrozenDraft(null)
      setScript(null)
      setEngineFocus(null)
      setCallout(null)
      setShowFinale(false)
      rewindTopRef.current = null
      botTargetsRef.current.clear()
      projectilesRef.current.length = 0
      shockwavesRef.current.length = 0
      if (flowWrapEl) flowWrapEl.scrollTop = 0
      if (!silent) toast.info('已恢复自动分段结果')
    },
    [flowWrapEl],
  )

  const startReplay = useCallback(() => {
    if (!draft || !canReplayAutoSplit(draft)) return
    const compiled = compileReplayScript(draft, runInfo)
    const sound = getSound()
    sound.setEnabled(sfxOn)
    sound.setVolume(volumePct / 100)

    runtimeRef.current = {
      ...runtimeRef.current,
      t: 0,
      lastTs: 0,
      paused: false,
      bootedSlots: 0,
      lastScannedPageKey: '',
      lastScanCount: -1,
      lastDisIdx: -1,
      lastCutCount: -1,
      lastPartyCount: -1,
      lastWholeConfirmed: false,
      preCutIdx: -1,
      weldPlayed: false,
      finalePlayed: false,
      userWheelUntil: 0,
    }

    botTargetsRef.current.clear()
    projectilesRef.current.length = 0
    shockwavesRef.current.length = 0
    rewindTopRef.current = null
    uiCacheRef.current = {
      pct: -1,
      stepTag: '',
      stepDesc: '',
      activeActIdx: -1,
      dockKeySig: '',
      bootedCount: -1,
      calloutSig: '',
      engineFocus: null,
    }

    setFrozenDraft(draft)
    setScript(compiled)
    setMilestone(INITIAL_MILESTONE)
    setProgress(0)
    setPaused(false)
    setHudOpen(false)
    setShowFinale(false)
    setCallout(null)
    setEngineFocus(null)
    setBootedCount(0)
    setActive(true)
    if (flowWrapEl) flowWrapEl.scrollTop = 0

    sound.rewindSweep()
    if (bgmStyle !== 'off') sound.startBgm()
  }, [draft, runInfo, getSound, sfxOn, volumePct, bgmStyle, flowWrapEl])

  const slots = useMemo(() => (script ? buildBotSlots(script) : []), [script])

  useEffect(() => {
    if (!active || !script) return
    const sound = getSound()
    let rafId = 0

    const stepFrame = (now: number) => {
      const rt = runtimeRef.current
      const dt = rt.lastTs ? Math.min(64, now - rt.lastTs) : 16
      rt.lastTs = now
      if (!rt.paused) rt.t += (dt * rt.speed) / script.baseDurationMs

      if (rt.t >= 1) {
        stopReplay(true)
        toast.success(`推演完成：${script.totalPages} 页已整理为 ${script.cutSteps.length + 1} 份材料`)
        return
      }

      const ev = evaluateReplayFrame({ t: rt.t, now, script, slotCount: slots.length, flowWrapEl, rt, sound })
      sound.setBgmIntensity(ev.bgmIntensity)
      botTargetsRef.current = ev.targets
      rewindTopRef.current = ev.rewindTopPx

      const cache = uiCacheRef.current
      const pct = Math.min(100, Math.floor(rt.t * 100))
      if (pct !== cache.pct) {
        cache.pct = pct
        setProgress(rt.t)
      }
      if (ev.stepTag !== cache.stepTag) {
        cache.stepTag = ev.stepTag
        setStepTag(ev.stepTag)
      }
      if (ev.stepDesc !== cache.stepDesc) {
        cache.stepDesc = ev.stepDesc
        setStepDesc(ev.stepDesc)
      }
      if (ev.activeActIdx !== cache.activeActIdx) {
        cache.activeActIdx = ev.activeActIdx
        setActiveActIdx(ev.activeActIdx)
      }
      const dockKeySig = ev.activeDockKeys.join(',')
      if (dockKeySig !== cache.dockKeySig) {
        cache.dockKeySig = dockKeySig
        setActiveDockKeys(ev.activeDockKeys)
      }
      if (ev.bootedCount !== cache.bootedCount) {
        cache.bootedCount = ev.bootedCount
        setBootedCount(ev.bootedCount)
      }
      const calloutSig = ev.callout
        ? `${ev.callout.tag}|${ev.callout.body}|${Math.round(ev.callout.x / 6)}|${Math.round(ev.callout.y / 6)}`
        : ''
      if (calloutSig !== cache.calloutSig) {
        cache.calloutSig = calloutSig
        setCallout(ev.callout)
      }
      if (ev.engineFocus !== cache.engineFocus) {
        cache.engineFocus = ev.engineFocus
        setEngineFocus(ev.engineFocus)
      }

      if (rt.t >= 0.962 && !rt.finalePlayed) {
        rt.finalePlayed = true
        setShowFinale(true)
        sound.finaleChord()
      }

      const m = ev.milestone
      const changed =
        m.scanCount !== rt.lastScanCount ||
        m.disagreeStationIdx !== rt.lastDisIdx ||
        m.cutCount !== rt.lastCutCount ||
        m.partyCount !== rt.lastPartyCount ||
        m.wholeConfirmed !== rt.lastWholeConfirmed

      if (changed) {
        emitMilestoneEffects({
          t: rt.t,
          next: m,
          rt,
          script,
          sound,
          projectiles: projectilesRef.current,
          shockwaves: shockwavesRef.current,
        })
        rt.lastScanCount = m.scanCount
        rt.lastDisIdx = m.disagreeStationIdx
        rt.lastCutCount = m.cutCount
        rt.lastPartyCount = m.partyCount
        rt.lastWholeConfirmed = m.wholeConfirmed
        setMilestone(m)
      }

      rafId = window.requestAnimationFrame(stepFrame)
    }

    rafId = window.requestAnimationFrame(stepFrame)
    return () => window.cancelAnimationFrame(rafId)
  }, [active, script, slots.length, flowWrapEl, getSound, stopReplay])

  const projectedDraft = useMemo(() => {
    if (!active || !frozenDraft || !script) return draft
    return projectDraftAt(frozenDraft, script, milestone)
  }, [active, frozenDraft, script, milestone, draft])

  const onTogglePause = useCallback(() => {
    setPaused((prev) => {
      const next = !prev
      if (next) soundRef.current?.stopBgm()
      else if (bgmStyle !== 'off') soundRef.current?.startBgm()
      return next
    })
  }, [bgmStyle])

  const onSeek = useCallback((targetT: number) => {
    const rt = runtimeRef.current
    rt.t = Math.max(0, Math.min(0.99, targetT))
    rt.userWheelUntil = 0
    rt.lastCutCount = -1
    setShowFinale(false)
    rt.finalePlayed = false
  }, [])

  const onBgmChange = useCallback(
    (style: ReplayBgmStyle) => {
      setBgmStyle(style)
      getSound().setBgmStyle(style, active && !paused)
    },
    [getSound, active, paused],
  )

  const onToggleSfx = useCallback(() => {
    setSfxOn((prev) => {
      const next = !prev
      const s = getSound()
      s.setEnabled(next)
      if (next && active && !paused && bgmStyle !== 'off') s.startBgm()
      return next
    })
  }, [getSound, active, paused, bgmStyle])

  const onVolumeChange = useCallback(
    (pct: number) => {
      setVolumePct(pct)
      const s = getSound()
      s.setVolume(pct / 100)
      if (!sfxOn) {
        setSfxOn(true)
        s.setEnabled(true)
        if (active && !paused && bgmStyle !== 'off') s.startBgm()
      }
    },
    [getSound, sfxOn, active, paused, bgmStyle],
  )

  const effectiveReplayCols = active && script ? Math.min(Math.max(1, maxColsAllowed), script.idealCols) : null

  const overlayProps: ReplayStageProps | null =
    active && script
      ? {
          script,
          slots,
          progress,
          stepTag,
          stepDesc,
          activeActIdx,
          activeDockKeys,
          bootedCount,
          rewindTopRef,
          callout,
          showFinale,
          hudOpen,
          paused,
          speed,
          bgmStyle,
          autoFollow,
          sfxOn,
          volumePct,
          botTargetsRef,
          projectilesRef,
          shockwavesRef,
          onToggleHud: () => setHudOpen((v) => !v),
          onTogglePause,
          onRestart: startReplay,
          onSeek,
          onSpeedChange: setSpeed,
          onBgmChange,
          onToggleFollow: () => setAutoFollow((v) => !v),
          onToggleSfx,
          onVolumeChange,
          onStop: () => stopReplay(false),
        }
      : null

  return {
    canReplay,
    active,
    projectedDraft,
    effectiveReplayCols,
    replayEngineFocus: engineFocus,
    startReplay,
    stopReplay,
    overlayProps,
  }
}
