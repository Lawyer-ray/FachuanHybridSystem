import type { EngineDisagreement } from '../../../types'
import { findPageCard, followScrollToElement, pageNormPoint, rectBoxOf } from './replay-dom'
import type { ReplayMilestone } from './replay-projection'
import type { ReplayScript } from './replay-script'
import type { ReplaySoundEngine } from './replay-sound'
import type { ActiveBotTarget, StageCalloutState, StageProjectile, StageShockwave } from './ReplayStageOverlay'

export interface ReplayRuntimeState {
  t: number
  lastTs: number
  paused: boolean
  speed: number
  autoFollow: boolean
  hudOpen: boolean
  bootedSlots: number
  lastScannedPageKey: string
  lastScanCount: number
  lastDisIdx: number
  lastCutCount: number
  lastPartyCount: number
  lastWholeConfirmed: boolean
  preCutIdx: number
  weldPlayed: boolean
  finalePlayed: boolean
  userWheelUntil: number
}

export interface FrameEvaluation {
  milestone: ReplayMilestone
  stepTag: string
  stepDesc: string
  activeActIdx: number
  activeDockKeys: string[]
  bootedCount: number
  rewindTopPx: number | null
  callout: StageCalloutState | null
  engineFocus: EngineDisagreement | null
  targets: Map<string, ActiveBotTarget>
  bgmIntensity: number
}

/** 根据当前时间进度 t 计算四幕工位、镜头跟焦与里程碑快照（单层早返回，嵌套深度 ≤ 3） */
export function evaluateReplayFrame(params: {
  t: number
  now: number
  script: ReplayScript
  slotCount: number
  flowWrapEl: HTMLDivElement | null
  rt: ReplayRuntimeState
  sound: ReplaySoundEngine
}): FrameEvaluation {
  const { t, now, script, slotCount, flowWrapEl, rt, sound } = params
  const targets = new Map<string, ActiveBotTarget>()
  const canFollow = rt.autoFollow && now >= rt.userWheelUntil
  const rewindTopPx = t < 0.085 ? window.innerHeight * (0.92 - (t / 0.085) * 0.82) : null

  const tScanEnd = script.hasDisagreements ? 0.485 : 0.68
  const tDisEnd = script.hasDisagreements ? 0.725 : 0.68
  const tPartyStart = script.isPdfPack ? (script.partySteps.length > 0 ? 0.875 : 0.955) : tDisEnd + 0.04

  // ACT 1：时光倒带与停机坪通电自检
  if (t < 0.125) {
    let booted = rt.bootedSlots
    if (t >= 0.04) {
      const targetBooted = Math.min(slotCount, Math.floor(((t - 0.04) / 0.075) * slotCount) + 1)
      while (rt.bootedSlots < targetBooted) {
        sound.dockBootPing(rt.bootedSlots, slotCount)
        rt.bootedSlots += 1
      }
      booted = targetBooted
    }
    return {
      milestone: { scanCount: 0, disagreeStationIdx: -1, cutCount: 0, partyCount: 0, wholeConfirmed: false },
      stepTag: 'STEP 1',
      stepDesc: `时光倒带 · 恢复未分段初始态 & ${slotCount} 台机甲自检`,
      activeActIdx: 0,
      activeDockKeys: [],
      bootedCount: booted,
      rewindTopPx,
      callout: null,
      engineFocus: null,
      targets,
      bgmIntensity: 1,
    }
  }

  // ACT 2：1~4 引擎双层梯队协同精扫
  if (t < tScanEnd) {
    const local = (t - 0.125) / (tScanEnd - 0.125)
    const scanCount = Math.min(script.scanSteps.length, Math.max(1, Math.floor(local * (script.scanSteps.length + 1))))
    const curStep = script.scanSteps[scanCount - 1]
    if (curStep) {
      const card = findPageCard({ mi: curStep.mi, p: curStep.p })
      if (canFollow) followScrollToElement(flowWrapEl, card, rt.hudOpen, 0.42)
      const pr = rectBoxOf(card)
      const basePct = curStep.block ? Math.min(0.88, Math.max(0.16, curStep.block.rect.y + 0.03)) : 0.45
      script.engines.forEach((eng, idx) => {
        const isLeft = idx % 2 === 0
        const tierOffset = Math.floor(idx / 2) * 64
        const yLine = Math.min(pr.bottom - 14, Math.max(pr.top + 18, pr.top + pr.h * basePct + tierOffset - 24))
        targets.set(eng.key, {
          key: eng.key,
          tx: isLeft ? pr.left + 12 : pr.right - 12,
          ty: yLine,
          tether: {
            x: isLeft ? pr.right - 12 : pr.left + 12,
            y: yLine,
            color: eng.color,
            dashed: eng.dashed,
            width: idx === 0 ? 2.4 : 2.0,
          },
        })
      })
    }
    return {
      milestone: { scanCount, disagreeStationIdx: -1, cutCount: 0, partyCount: 0, wholeConfirmed: false },
      stepTag: 'STEP 2',
      stepDesc: `${script.engines.length} 引擎梯队协同精扫 · 第 ${curStep?.p ?? 1}/${script.totalPages} 页 (${scanCount}/${script.scanSteps.length})`,
      activeActIdx: 1,
      activeDockKeys: script.engines.map((e) => e.key),
      bootedCount: slotCount,
      rewindTopPx,
      callout: null,
      engineFocus: null,
      targets,
      bgmIntensity: 2,
    }
  }

  // ACT 3：分歧质检官定点复核（无分歧包自动跳过）
  if (script.hasDisagreements && t < tDisEnd) {
    const local = (t - tScanEnd) / (tDisEnd - tScanEnd)
    const idx = Math.min(script.disagreeStations.length - 1, Math.floor(local * script.disagreeStations.length))
    const st = script.disagreeStations[idx]
    let callout: StageCalloutState | null = null
    if (st) {
      const card = findPageCard({ mi: st.mi, p: st.p })
      if (canFollow) followScrollToElement(flowWrapEl, card, rt.hudOpen, 0.45)
      const bRect = st.disagreement.blocks?.[0]?.rect
      const pt = bRect
        ? pageNormPoint({ mi: st.mi, p: st.p }, bRect.x + bRect.w * 0.5, bRect.y + bRect.h * 0.5)
        : pageNormPoint({ mi: st.mi, p: st.p }, 0.5, 0.36)
      targets.set('spark', {
        key: 'spark',
        tx: pt.x,
        ty: pt.y - 38,
        tether: { x: pt.x, y: pt.y, color: '#ef4444', dashed: false, width: 2.4 },
        reticle: { x: pt.x, y: pt.y, r: 22, color: '#f59e0b' },
      })
      callout = { x: pt.x, y: Math.max(150, pt.y - 68), color: '#f59e0b', tag: `⚡ ${st.tag}`, body: st.detail }
    }
    return {
      milestone: {
        scanCount: script.scanSteps.length,
        disagreeStationIdx: idx,
        cutCount: 0,
        partyCount: 0,
        wholeConfirmed: false,
      },
      stepTag: 'STEP 3',
      stepDesc: `分歧质检官定点复核 · P${st?.p ?? 1}（累计 ${st?.cumCount ?? 0}/${script.totalDisagreements} 处）`,
      activeActIdx: 2,
      activeDockKeys: ['spark'],
      bootedCount: slotCount,
      rewindTopPx,
      callout,
      engineFocus: st?.disagreement ?? null,
      targets,
      bgmIntensity: 3,
    }
  }

  // ACT 4A：逐缝挥刀拆卷 / 整卷连贯确认
  if (t < tPartyStart && script.isPdfPack) {
    return evaluateSplitPhase({ t, tDisEnd, tPartyStart, script, slotCount, flowWrapEl, rt, sound, canFollow, rewindTopPx })
  }

  // ACT 4B：当事人光纤溯源
  if (script.partySteps.length > 0 && t < 0.962) {
    const local = (t - tPartyStart) / Math.max(0.01, 0.962 - tPartyStart)
    const partyCount = Math.min(script.partySteps.length, Math.floor(local * script.partySteps.length) + 1)
    const pStep = script.partySteps[partyCount - 1]
    let callout: StageCalloutState | null = null
    if (pStep) {
      const card = findPageCard(pStep.ref)
      if (canFollow) followScrollToElement(flowWrapEl, card, rt.hudOpen, 0.45)
      const pt = pStep.rect
        ? pageNormPoint(pStep.ref, pStep.rect.x + pStep.rect.w * 0.5, pStep.rect.y + pStep.rect.h * 0.5)
        : pageNormPoint(pStep.ref, 0.5, 0.42)
      targets.set('trace', {
        key: 'trace',
        tx: pt.x,
        ty: pt.y - 34,
        tether: { x: window.innerWidth - 280, y: window.innerHeight - 160, color: '#16a34a', dashed: false, width: 2.6 },
        reticle: { x: pt.x, y: pt.y, r: 20, color: '#16a34a' },
      })
      callout = {
        x: pt.x,
        y: Math.max(150, pt.y - 64),
        color: '#22c55e',
        tag: `⛓ P${pStep.ref.p} 主体溯源`,
        body: `自动填入${pStep.fieldKey}：${pStep.value}`,
      }
    }
    return {
      milestone: {
        scanCount: script.scanSteps.length,
        disagreeStationIdx: script.disagreeStations.length - 1,
        cutCount: script.cutSteps.length,
        partyCount,
        wholeConfirmed: true,
      },
      stepTag: 'STEP 4',
      stepDesc: `当事人溯源 · 从 P${pStep?.ref.p ?? 1} 提取并回填「${pStep?.fieldKey ?? '委托人'}」`,
      activeActIdx: 3,
      activeDockKeys: ['trace'],
      bootedCount: slotCount,
      rewindTopPx,
      callout,
      engineFocus: null,
      targets,
      bgmIntensity: 3,
    }
  }

  // 终幕收官
  return {
    milestone: {
      scanCount: script.scanSteps.length,
      disagreeStationIdx: script.disagreeStations.length - 1,
      cutCount: script.cutSteps.length,
      partyCount: script.partySteps.length,
      wholeConfirmed: true,
    },
    stepTag: 'STEP 4',
    stepDesc: '识别推演完成 · 归档结果已就位',
    activeActIdx: 3,
    activeDockKeys: [],
    bootedCount: slotCount,
    rewindTopPx,
    callout: null,
    engineFocus: null,
    targets,
    bgmIntensity: 3,
  }
}

function evaluateSplitPhase(params: {
  t: number
  tDisEnd: number
  tPartyStart: number
  script: ReplayScript
  slotCount: number
  flowWrapEl: HTMLDivElement | null
  rt: ReplayRuntimeState
  sound: ReplaySoundEngine
  canFollow: boolean
  rewindTopPx: number | null
}): FrameEvaluation {
  const { t, tDisEnd, tPartyStart, script, slotCount, flowWrapEl, rt, sound, canFollow, rewindTopPx } = params
  const targets = new Map<string, ActiveBotTarget>()

  if (!script.hasCuts) {
    const wholeConfirmed = t > (tDisEnd + tPartyStart) * 0.5
    const pCheck = Math.min(script.totalPages, Math.max(1, Math.ceil(((t - tDisEnd) / (tPartyStart - tDisEnd)) * script.totalPages)))
    const card = findPageCard({ mi: 0, p: pCheck })
    if (canFollow) followScrollToElement(flowWrapEl, card, rt.hudOpen, 0.44)
    const pr = rectBoxOf(card)
    targets.set('blade', { key: 'blade', tx: pr.x, ty: pr.top + 26, reticle: { x: pr.x, y: pr.y, r: 26, color: '#22c55e' } })
    return {
      milestone: {
        scanCount: script.scanSteps.length,
        disagreeStationIdx: script.disagreeStations.length - 1,
        cutCount: 0,
        partyCount: 0,
        wholeConfirmed,
      },
      stepTag: 'STEP 4',
      stepDesc: `连页核验官确认 · 全卷 ${script.totalPages} 页语义连贯无需切分`,
      activeActIdx: 3,
      activeDockKeys: ['blade'],
      bootedCount: slotCount,
      rewindTopPx,
      callout: {
        x: pr.x,
        y: Math.max(150, pr.top - 8),
        color: '#22c55e',
        tag: '🔗 整卷语义连贯确认',
        body: `共 ${script.totalPages} 页确认归为同一份材料`,
      },
      engineFocus: null,
      targets,
      bgmIntensity: 3,
    }
  }

  const maxCuts = script.cutSteps.length
  const exact = ((t - tDisEnd) / Math.max(0.01, tPartyStart - tDisEnd)) * maxCuts
  const curCutIdx = Math.min(maxCuts - 1, Math.floor(exact))
  const cutCount = Math.min(maxCuts, curCutIdx + 1)
  if (exact - curCutIdx > 0.65 && rt.preCutIdx !== curCutIdx + 1 && curCutIdx < maxCuts - 1) {
    rt.preCutIdx = curCutIdx + 1
    sound.plasmaPreCharge()
  }
  const curCut = script.cutSteps[curCutIdx]
  let callout: StageCalloutState | null = null
  if (curCut) {
    const targetNode = document.getElementById(`seg-${cutCount}`) ?? findPageCard(curCut.lastRef)
    if (canFollow) followScrollToElement(flowWrapEl, targetNode, rt.hudOpen, 0.48)
    const pr = rectBoxOf(findPageCard(curCut.lastRef))
    const bx = pr.right + 6
    const by = pr.top + 28
    targets.set('blade', { key: 'blade', tx: bx, ty: by, tether: { x: bx, y: pr.bottom - 12, color: '#a855f7', dashed: true, width: 2.8 } })
    callout = { x: bx, y: Math.max(150, by - 36), color: '#a855f7', tag: `✂ 第 ${curCutIdx + 1}/${maxCuts} 刀`, body: `切出《${curCut.seg.fn}》` }
  }
  return {
    milestone: {
      scanCount: script.scanSteps.length,
      disagreeStationIdx: script.disagreeStations.length - 1,
      cutCount,
      partyCount: 0,
      wholeConfirmed: false,
    },
    stepTag: 'STEP 4',
    stepDesc: `边界裁切师逐缝拆卷 · 已切出 ${cutCount + 1}/${maxCuts + 1} 份材料`,
    activeActIdx: 3,
    activeDockKeys: ['blade'],
    bootedCount: slotCount,
    rewindTopPx,
    callout,
    engineFocus: null,
    targets,
    bgmIntensity: 3,
  }
}

/** 里程碑递进时触发一次对应音效、光珠飞弹与裁切刀光 */
export function emitMilestoneEffects(params: {
  t: number
  next: ReplayMilestone
  rt: ReplayRuntimeState
  script: ReplayScript
  sound: ReplaySoundEngine
  projectiles: StageProjectile[]
  shockwaves: StageShockwave[]
}): void {
  const { t, next, rt, script, sound, projectiles, shockwaves } = params
  const pushProj = (sx: number, sy: number, tx: number, ty: number, color: string, label?: string) => {
    projectiles.push({ sx, sy, cx: (sx + tx) * 0.5, cy: Math.min(sy, ty) - 34, tx, ty, p: 0, speed: 0.042, color, label })
  }
  const pushRing = (x: number, y: number, color: string, maxR = 60) => {
    shockwaves.push({ kind: 'ring', x, y, r: 6, maxR, life: 1, color })
  }

  if (t >= 0.125 && next.scanCount > rt.lastScanCount && rt.lastScanCount >= 0) {
    const st = script.scanSteps[next.scanCount - 1]
    if (st) {
      const pk = `${st.mi}:${st.p}`
      if (pk !== rt.lastScannedPageKey) {
        rt.lastScannedPageKey = pk
        sound.pageScanGlide(st.p)
      } else {
        sound.boxLockTick(next.scanCount, st.p)
      }
      const pt = st.block
        ? pageNormPoint({ mi: st.mi, p: st.p }, st.block.rect.x + st.block.rect.w, st.block.rect.y)
        : pageNormPoint({ mi: st.mi, p: st.p }, 0.8, 0.4)
      pushProj(pt.x, pt.y, window.innerWidth - 260, 120, '#16a34a')
    }
  }

  if (next.disagreeStationIdx > rt.lastDisIdx && next.disagreeStationIdx >= 0) {
    const st = script.disagreeStations[next.disagreeStationIdx]
    if (st) {
      sound.divergenceLock(next.disagreeStationIdx)
      const pt = pageNormPoint({ mi: st.mi, p: st.p }, 0.5, 0.36)
      const railBadge = rectBoxOf(document.querySelector('[data-engine-disagreement-entry]'))
      pushRing(pt.x, pt.y, '#f59e0b', 62)
      pushProj(pt.x, pt.y, railBadge.x, railBadge.y, '#f59e0b', `→ ${st.cumCount}`)
      pushProj(pt.x, pt.y, window.innerWidth - 250, 180, '#eab308')
    }
  }

  if (next.cutCount > rt.lastCutCount && rt.lastCutCount >= 0 && next.cutCount > 0) {
    const cutStep = script.cutSteps[next.cutCount - 1]
    if (cutStep) {
      sound.plasmaSlice(next.cutCount)
      const pr = rectBoxOf(findPageCard(cutStep.lastRef))
      shockwaves.push({ kind: 'slash', x1: pr.right + 5, y1: pr.top - 6, x2: pr.right + 5, y2: pr.bottom + 6, life: 1, color: '#a855f7' })
      pushRing(pr.right + 5, pr.y, '#a855f7', 66)
      pushProj(pr.x, pr.y, 130, 180 + next.cutCount * 24, '#7c3aed', cutStep.seg.fn.slice(0, 6))
    }
  }

  if (next.wholeConfirmed && !rt.lastWholeConfirmed && !rt.weldPlayed) {
    rt.weldPlayed = true
    sound.weldConfirm()
  }

  if (next.partyCount > rt.lastPartyCount && rt.lastPartyCount >= 0 && next.partyCount > 0) {
    const pStep = script.partySteps[next.partyCount - 1]
    if (pStep) {
      sound.provenanceHandshake()
      const pt = pageNormPoint(pStep.ref, 0.5, 0.45)
      pushRing(pt.x, pt.y, '#16a34a', 64)
      pushProj(pt.x, pt.y, window.innerWidth - 240, window.innerHeight - 160, '#16a34a', pStep.fieldKey)
    }
  }
}
