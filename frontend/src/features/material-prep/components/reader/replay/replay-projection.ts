import { initialSegments } from '../../../draft/initial'
import type { DraftState, InfoField, PositionedBlock, Segment } from '../../../types'
import type { ReplayScript } from './replay-script'

export interface ReplayMilestone {
  /** 已完成的扫字步数 (0..scanSteps.length) */
  scanCount: number
  /** 已解锁的分歧站索引 (-1 = 无) */
  disagreeStationIdx: number
  /** 已切出的段数 (0 = 初始未分段整卷；>= cutSteps.length 全部落位) */
  cutCount: number
  /** 已回填的当事人数量 (0..partySteps.length) */
  partyCount: number
  /** 无切分材料是否已确认归名 */
  wholeConfirmed: boolean
}

/**
 * 零副作用虚拟投影草稿：绝不修改 store 与后端 draft_state，
 * 仅按推演里程碑把冻结的真实草稿投影为当前帧的展示态。
 */
export function projectDraftAt(
  realDraft: DraftState,
  script: ReplayScript,
  m: ReplayMilestone,
): DraftState {
  // 1. 计算当前帧已解锁的定位块与正文覆盖页集合
  const unlockedBlocksByKey = new Set<string>()
  const unlockedPages = new Set<string>()
  for (let i = 0; i < Math.min(m.scanCount, script.scanSteps.length); i++) {
    const st = script.scanSteps[i]!
    unlockedPages.add(`${st.mi}:${st.p}`)
    if (st.blockKey) unlockedBlocksByKey.add(st.blockKey)
  }

  // 从真实草稿收集所有已解锁的 blocks 与按比例切片的正文
  const scanRatio = script.scanSteps.length > 0 ? Math.min(1, m.scanCount / script.scanSteps.length) : 1
  const allBlocksUnlocked = m.scanCount >= script.scanSteps.length

  const collectBlocksForRefs = (refs: { mi: number; p: number }[]): PositionedBlock[] | undefined => {
    const refKeys = new Set(refs.map((r) => `${r.mi}:${r.p}`))
    const out: PositionedBlock[] = []
    for (const seg of realDraft.segs) {
      if (!seg.blocks?.length) continue
      const perPage = new Map<number, number>()
      for (const b of seg.blocks) {
        const ref = seg.refs.find((r) => r.p === b.page)
        if (!ref) continue
        const idx = perPage.get(b.page) ?? 0
        perPage.set(b.page, idx + 1)
        if (!refKeys.has(`${ref.mi}:${ref.p}`)) continue
        if (allBlocksUnlocked || unlockedBlocksByKey.has(`${seg.id}:${b.page}:${idx}`)) {
          out.push(b)
        }
      }
    }
    return out.length > 0 ? out : undefined
  }

  const collectMdForRefs = (refs: { mi: number; p: number }[]): string | undefined => {
    if (m.scanCount <= 0) return undefined
    const refKeys = new Set(refs.map((r) => `${r.mi}:${r.p}`))
    const chunks: string[] = []
    for (const seg of realDraft.segs) {
      if (!seg.md) continue
      const overlaps = seg.refs.some((r) => refKeys.has(`${r.mi}:${r.p}`) && unlockedPages.has(`${r.mi}:${r.p}`))
      if (!overlaps) continue
      if (allBlocksUnlocked) {
        chunks.push(seg.md)
      } else {
        const take = Math.max(24, Math.round(seg.md.length * scanRatio))
        chunks.push(seg.md.slice(0, take))
      }
    }
    return chunks.length > 0 ? chunks.join('\n\n') : undefined
  }

  // 2. 计算当前帧的分段结构（从 initialSegments 逐刀裂变至 realDraft.segs）
  let segs: Segment[]
  const maxCuts = script.cutSteps.length
  if (!script.hasCuts) {
    if (m.wholeConfirmed) {
      segs = realDraft.segs.map((s) => ({
        ...s,
        blocks: allBlocksUnlocked ? s.blocks : collectBlocksForRefs(s.refs),
        md: allBlocksUnlocked ? s.md : collectMdForRefs(s.refs),
      }))
    } else {
      segs = initialSegments(realDraft.mats).map((s) => ({
        ...s,
        blocks: collectBlocksForRefs(s.refs),
        md: collectMdForRefs(s.refs),
      }))
    }
  } else if (m.cutCount <= 0) {
    // 使用固定 id（'replay-rem'），保证后续逐刀切出时，未切余卷里的页卡始终复用同一 section、
    // 绝不因 key 变化而整批卸载重载导致页面闪烁。
    segs = initialSegments(realDraft.mats).map((s, idx) => ({
      ...s,
      id: idx === 0 ? 'replay-rem' : `replay-rem-mat-${idx}`,
      blocks: collectBlocksForRefs(s.refs),
      md: collectMdForRefs(s.refs),
    }))
  } else if (m.cutCount >= maxCuts) {
    segs = realDraft.segs
  } else {
    const confirmed = realDraft.segs.slice(0, m.cutCount)
    const usedKeys = new Set(confirmed.flatMap((s) => s.refs.map((r) => `${r.mi}:${r.p}`)))
    const remRefs = realDraft.segs.flatMap((s) => s.refs).filter((r) => !usedKeys.has(`${r.mi}:${r.p}`))
    if (remRefs.length > 0) {
      const first = remRefs[0]!
      const srcName = realDraft.mats[first.mi]?.customName || realDraft.mats[first.mi]?.n || '余卷'
      segs = [
        ...confirmed,
        {
          id: 'replay-rem',
          t: '',
          fn: `${srcName.replace(/\.[^.]+$/, '')}-P${first.p}（待切余卷）`,
          fnAuto: `${srcName.replace(/\.[^.]+$/, '')}-P${first.p}（待切余卷）`,
          refs: remRefs,
          manual: false,
          blocks: collectBlocksForRefs(remRefs),
          md: collectMdForRefs(remRefs),
        },
      ]
    } else {
      segs = confirmed
    }
  }

  // 3. 计算当前帧已解锁的双擎/多擎分歧
  const allDis = realDraft.engineDisagreements ?? []
  let engineDisagreements = allDis
  if (script.hasDisagreements) {
    if (m.disagreeStationIdx < 0) {
      engineDisagreements = []
    } else {
      const st = script.disagreeStations[Math.min(m.disagreeStationIdx, script.disagreeStations.length - 1)]
      engineDisagreements = st ? allDis.slice(0, st.unlockCount) : []
    }
  }

  // 4. 计算当前帧已回填的当事人字段（未到达溯源幕时隐藏自动识别值，人工手填字段保持原样）
  const unlockedPartyKeys = new Set(script.partySteps.slice(0, m.partyCount).map((p) => p.fieldKey))
  const managedPartyKeys = new Set(script.partySteps.map((p) => p.fieldKey))
  const infos: InfoField[] = realDraft.infos.map((f) => {
    if (!managedPartyKeys.has(f.k) || unlockedPartyKeys.has(f.k)) return f
    return { ...f, v: '', src: '', srcRef: null }
  })

  return {
    ...realDraft,
    segs,
    engineDisagreements,
    infos,
  }
}
