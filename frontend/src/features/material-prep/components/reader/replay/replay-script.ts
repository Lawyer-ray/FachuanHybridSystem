import type { CloudEngine, DraftState, EngineDisagreement, PageKey, PositionedBlock, Segment } from '../../../types'
import { CLOUD_ENGINES, normalizeCloudSelection } from '../../../types'
import { cloudShortLabel } from '../platform-selection'
import type { RunInfo } from '../use-run-info'

export type ReplayBgmStyle = 'off' | 'cyber' | 'workshop'

export interface ReplayEngineBotSpec {
  key: CloudEngine
  label: string
  callsign: string
  color: string
  dashed: boolean
  dualCapable: boolean
}

export interface ReplayScanStep {
  mi: number
  p: number
  block?: PositionedBlock
  segId: string
  blockKey?: string
}

export interface ReplayDisagreeStation {
  mi: number
  p: number
  disagreement: EngineDisagreement
  cumCount: number
  /** 到本站为止应解锁的分歧前缀数量 */
  unlockCount: number
  tag: string
  detail: string
}

export interface ReplayCutStep {
  segIndex: number
  seg: Segment
  /** 该段最后一页（切缝落在该页后） */
  lastRef: PageKey
}

export interface ReplayPartyStep {
  fieldKey: string
  value: string
  src: string
  ref: PageKey
  rect?: { x: number; y: number; w: number; h: number }
}

export interface ReplayScript {
  totalPages: number
  totalChars: number
  totalDisagreements: number
  isPdfPack: boolean
  hasCuts: boolean
  hasDisagreements: boolean
  engines: ReplayEngineBotSpec[]
  scanSteps: ReplayScanStep[]
  disagreeStations: ReplayDisagreeStation[]
  cutSteps: ReplayCutStep[]
  partySteps: ReplayPartyStep[]
  /** 推演建议的并排列数（1页→1列，≤4页→2列，>4页→3列） */
  idealCols: number
  /** 1x 基准时长（ms），默认 0.5x 播放即为 2 倍从容时长 */
  baseDurationMs: number
}

const ENGINE_STYLE: Record<CloudEngine, { color: string; role: string; dashed: boolean; dualCapable: boolean }> = {
  mineru: { color: '#16a34a', role: '主擎', dashed: false, dualCapable: true },
  paddleocr_vl: { color: '#f59e0b', role: '视觉', dashed: true, dualCapable: true },
  textin: { color: '#6366f1', role: '版面', dashed: true, dualCapable: true },
  deepseek: { color: '#06b6d4', role: '护航', dashed: true, dualCapable: false },
}

/**
 * 门禁：仅当材料包已完成自动分段（存在后端 splitRef，或已识别出正文/定位框）时才允许回放。
 * 新上传未拆分的包返回 false，所有隐藏暗门保持静默。
 */
export function canReplayAutoSplit(draft: DraftState | null | undefined): boolean {
  if (!draft || draft.mats.length === 0) return false
  return draft.segs.some((s) => Boolean(s.splitRef || (s.md && s.md.trim().length > 0) || (s.blocks && s.blocks.length > 0)))
}

/** 推导本次识别实际参与的 1~4 个引擎列表（兼容历史单引擎/双引擎/三引擎/四引擎） */
export function resolveReplayEngines(draft: DraftState, runInfo: RunInfo | null): ReplayEngineBotSpec[] {
  const picked = new Set<CloudEngine>()

  if (runInfo?.dualEngines) {
    for (const raw of runInfo.dualEngines.split(',')) {
      const code = raw.trim() as CloudEngine
      if ((CLOUD_ENGINES as readonly string[]).includes(code)) picked.add(code)
    }
  }
  if (picked.size === 0 && runInfo?.cloudBackend && runInfo.cloudBackend !== 'auto') {
    const code = runInfo.cloudBackend as CloudEngine
    if ((CLOUD_ENGINES as readonly string[]).includes(code)) picked.add(code)
  }
  if (picked.size === 0 && draft.engineDisagreements?.length) {
    for (const d of draft.engineDisagreements) {
      for (const v of d.variants) {
        if ((CLOUD_ENGINES as readonly string[]).includes(v.engine)) picked.add(v.engine)
      }
    }
  }
  if (picked.size === 0 && draft.recognition?.engines?.length) {
    for (const e of normalizeCloudSelection(draft.recognition.engines)) picked.add(e)
  }
  if (picked.size === 0) picked.add('mineru')

  const ordered = CLOUD_ENGINES.filter((e) => picked.has(e))
  return ordered.map((key) => {
    const meta = ENGINE_STYLE[key]
    const label = cloudShortLabel(key)
    return {
      key,
      label,
      callsign: `${label} ${meta.role}`,
      color: meta.color,
      dashed: meta.dashed,
      dualCapable: meta.dualCapable,
    }
  })
}

/** 在任意真实草稿上编译自适应推演剧本：覆盖单页图片、整份长合同、9页合卷与百页大卷宗 */
export function compileReplayScript(draft: DraftState, runInfo: RunInfo | null): ReplayScript {
  const totalPages = draft.mats.reduce((sum, m) => sum + Math.max(1, m.pages), 0)
  const totalChars = draft.segs.reduce((sum, s) => sum + (s.md?.length ?? 0), 0)
  const isPdfPack = draft.mats.some((m) => m.k === 'pdf')
  const engines = resolveReplayEngines(draft, runInfo)

  // 1. 构建扫字关键帧（百页大卷宗自动均匀抽样至 ≤40 步，保证总时长舒适可控）
  const rawSteps: ReplayScanStep[] = []
  for (const seg of draft.segs) {
    if (seg.blocks && seg.blocks.length > 0) {
      const perPageCount = new Map<number, number>()
      for (const b of seg.blocks) {
        const ref = seg.refs.find((r) => r.p === b.page)
        if (!ref) continue
        const idx = perPageCount.get(b.page) ?? 0
        perPageCount.set(b.page, idx + 1)
        rawSteps.push({
          mi: ref.mi,
          p: ref.p,
          block: b,
          segId: seg.id,
          blockKey: `${seg.id}:${b.page}:${idx}`,
        })
      }
    } else {
      for (const ref of seg.refs) {
        rawSteps.push({ mi: ref.mi, p: ref.p, segId: seg.id })
      }
    }
  }
  const maxSteps = 38
  let scanSteps = rawSteps
  if (rawSteps.length > maxSteps) {
    scanSteps = []
    for (let i = 0; i < maxSteps; i++) {
      const idx = Math.min(rawSteps.length - 1, Math.round((i / (maxSteps - 1)) * (rawSteps.length - 1)))
      scanSteps.push(rawSteps[idx]!)
    }
  }

  // 2. 精选最多 5 个高价值分歧质检站点（覆盖全卷不同页码，避免逐条刷屏）
  const disagreements = draft.engineDisagreements ?? []
  const disagreeStations: ReplayDisagreeStation[] = []
  if (disagreements.length > 0) {
    const byPage = new Map<number, { first: EngineDisagreement; lastIdx: number }>()
    disagreements.forEach((d, idx) => {
      const prev = byPage.get(d.page_no)
      if (!prev) {
        byPage.set(d.page_no, { first: d, lastIdx: idx })
      } else {
        // 优先挑命中账号/身份证号或高危分歧作为该页代表
        const better =
          (d.anchor_hit && !prev.first.anchor_hit) || (d.severity === 'high' && prev.first.severity !== 'high')
            ? d
            : prev.first
        byPage.set(d.page_no, { first: better, lastIdx: idx })
      }
    })
    const pagesSorted = [...byPage.keys()].sort((a, b) => a - b)
    const maxStations = 5
    const chosenPages =
      pagesSorted.length <= maxStations
        ? pagesSorted
        : Array.from({ length: maxStations }, (_, i) => {
            const idx = Math.round((i / (maxStations - 1)) * (pagesSorted.length - 1))
            return pagesSorted[idx]!
          })

    const dualCount = engines.filter((e) => e.dualCapable).length
    const prefix = dualCount >= 3 ? `${dualCount}擎交叉` : '双擎交叉'
    chosenPages.forEach((pageNo, sIdx) => {
      const entry = byPage.get(pageNo)
      if (!entry) return
      const ref = findRefForPage(draft, pageNo)
      const isLast = sIdx === chosenPages.length - 1
      const unlockCount = isLast ? disagreements.length : entry.lastIdx + 1
      const v0 = entry.first.variants[0]?.text?.slice(0, 22) || ''
      const v1 = entry.first.variants[1]?.text?.slice(0, 22) || ''
      disagreeStations.push({
        mi: ref.mi,
        p: ref.p,
        disagreement: entry.first,
        cumCount: unlockCount,
        unlockCount,
        tag: `P${pageNo} ${prefix} · ${entry.first.anchor_hit ? '关键编号差异' : '字符比对核验'}`,
        detail: v0 && v1 ? `${v0} vs ${v1}` : entry.first.context.slice(0, 42),
      })
    })
  }

  // 3. 切段步骤：当实际段数 > 源素材数时存在切分（最多精选 10 刀重点动画，余段同步落位）
  const hasCuts = draft.segs.length > draft.mats.length
  const cutSteps: ReplayCutStep[] = []
  if (hasCuts) {
    draft.segs.forEach((seg, segIndex) => {
      const lastRef = seg.refs[seg.refs.length - 1]
      if (lastRef && segIndex < draft.segs.length - 1) {
        cutSteps.push({ segIndex, seg, lastRef })
      }
    })
  }

  // 4. 当事人溯源步骤（仅对自动识别填入的字段做光纤溯源）
  const partySteps: ReplayPartyStep[] = []
  for (const info of draft.infos) {
    if (!info.v.trim()) continue
    if (info.k !== '委托人' && info.k !== '对方当事人') continue
    if (info.src && !info.src.includes('自动识别')) continue
    const ref: PageKey = info.srcRef
      ? { mi: info.srcRef.mi, p: info.srcRef.p }
      : findPartyPageRef(draft, info.v) ?? { mi: 0, p: 1 }
    partySteps.push({
      fieldKey: info.k,
      value: info.v,
      src: info.src || '自动识别',
      ref,
      rect: info.srcRef?.rect,
    })
  }

  const idealCols = totalPages <= 1 ? 1 : totalPages <= 4 ? 2 : 3
  const baseDurationMs = totalPages <= 1 ? 11500 : totalPages <= 4 ? 15000 : 18000

  return {
    totalPages,
    totalChars,
    totalDisagreements: disagreements.length,
    isPdfPack,
    hasCuts,
    hasDisagreements: disagreeStations.length > 0,
    engines,
    scanSteps,
    disagreeStations,
    cutSteps,
    partySteps,
    idealCols,
    baseDurationMs,
  }
}

function findRefForPage(draft: DraftState, pageNo: number): PageKey {
  for (const seg of draft.segs) {
    const hit = seg.refs.find((r) => r.p === pageNo)
    if (hit) return hit
  }
  return draft.segs[0]?.refs[0] ?? { mi: 0, p: Math.max(1, pageNo) }
}

function findPartyPageRef(draft: DraftState, partyName: string): PageKey | null {
  const needle = partyName.trim().slice(0, 6)
  if (!needle) return null
  for (const seg of draft.segs) {
    for (const b of seg.blocks ?? []) {
      if (b.text.includes(needle)) {
        const hit = seg.refs.find((r) => r.p === b.page)
        if (hit) return hit
      }
    }
  }
  return null
}
