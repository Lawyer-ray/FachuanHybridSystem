import { fmtMoney } from '../../../domain'
import type { DealCase, DealLogAtt } from '../../../types'

/** 案件卡正文三视图：日志 / 文件夹 / 证据 */
export type CaseSectionView = 'logs' | 'folder' | 'evidence'

/** localStorage 键前缀：带 schema 版本，视图形状变了就升 v2（旧值自然回落默认） */
export const CASE_SECTION_VIEW_KEY_PREFIX = 'fc.caseSection.view.v1.'

export function caseSectionViewKey(caseId: number): string {
  return CASE_SECTION_VIEW_KEY_PREFIX + caseId
}

/** 读存下来的视图；脏值 / 缺失一律回落 null（调用方走默认视图） */
export function parseCaseSectionView(raw: string | null): CaseSectionView | null {
  return raw === 'logs' || raw === 'folder' || raw === 'evidence' ? raw : null
}

/** 读某案的视图偏好；localStorage 不可用（隐私模式/配额）时静默回落 null */
export function readCaseSectionView(caseId: number): CaseSectionView | null {
  try {
    return parseCaseSectionView(localStorage.getItem(caseSectionViewKey(caseId)))
  } catch {
    return null
  }
}

/** 记某案的视图偏好；只存合法三值，写失败不打断交互 */
export function writeCaseSectionView(caseId: number, view: CaseSectionView): void {
  try {
    localStorage.setItem(caseSectionViewKey(caseId), view)
  } catch {
    // 记不住就算了，不影响本次切换
  }
}

export interface MetaPart {
  k?: string
  v: string
  strong?: boolean
}

/** 案件 meta 行（空值不渲染）：审理机构 · 收案 · 案由 · 标的 · 保全 */
export function caseMetaParts(c: DealCase): MetaPart[] {
  const parts: MetaPart[] = []
  if (c.auth) parts.push({ v: c.auth, strong: true })
  if (c.from) parts.push({ k: '收案', v: c.from })
  if (c.cause) parts.push({ v: c.cause })
  const target = fmtMoney(c.target)
  if (target) parts.push({ k: '标的', v: target, strong: true })
  const preserv = fmtMoney(c.preserv)
  if (preserv) parts.push({ k: '保全', v: preserv, strong: true })
  return parts
}

/** 判决书地位顺序：原告系在前、被告系居中、第三人系靠后，执行 / 异议系按裁定书惯例；未知地位殿后保序 */
const STATUS_RANK: string[] = [
  '原告',
  '上诉人',
  '申请人',
  '申请执行人',
  '异议人',
  '被告',
  '被上诉人',
  '被申请人',
  '被执行人',
  '第三人',
  '原审第三人',
  '当事人',
]

/** 一组当事人在同一诉讼地位下的人名；`ours` 逐人带，因为同地位下可能既有我方也有对方 */
export interface PartyGroup {
  status: string
  people: Array<{ name: string; ours: boolean }>
}

/**
 * 诉讼地位行：按地位分组并按判决书逻辑排序（原告 → 被告 → 第三人），无地位的归「当事人」。
 *
 * 每个人的 `ours` 一路带到渲染层——「我方 / 对方」是律师看一案的第一个问题，
 * 而「原告 / 被告」回答不了它（我方既可能当原告也可能当被告）。
 */
export function legalStatusGroups(c: DealCase): PartyGroup[] {
  const groups: PartyGroup[] = []
  for (const p of c.parties) {
    if (!p.name) continue
    const status = p.status || '当事人'
    const g = groups.find((x) => x.status === status)
    if (g) g.people.push({ name: p.name, ours: p.ours })
    else groups.push({ status, people: [{ name: p.name, ours: p.ours }] })
  }
  const rank = (status: string) => {
    const i = STATUS_RANK.indexOf(status)
    return i === -1 ? STATUS_RANK.length : i
  }
  // Array.prototype.sort 稳定（ES2019+），未知地位之间保持出现顺序
  return [...groups].sort((a, b) => rank(a.status) - rank(b.status))
}

/**
 * 案件名是否已经写全了全部当事人姓名（项目页紧凑卡据此决定要不要再补一行当事人）。
 *
 * 保守判断：只做 `c.name.includes(p.name)` 的字面包含，不猜简称 / 别名；
 * 只要有一个非空当事人姓名没出现在案件名里就返回 false，渲染层照旧把当事人行露出来，
 * 免得标题信息不全时律师要再点进案件页才看得见谁诉谁。
 * 无当事人（或全是空名）视为已覆盖（true）：不凭空画一行「当事人」。
 *
 * 案件详情页 CaseSection 仍用 `legalStatusGroups` 全量展示地位行，不走这个判据。
 */
export function titleCoversParties(c: DealCase): boolean {
  const names = c.parties.map((p) => p.name).filter(Boolean)
  return names.every((name) => c.name.includes(name))
}

export interface TimelineEntry {
  key: string
  date: string
  text: string
  who: string
  attN: number
  /** 附件明细（可点预览）；同内容日志合并后为并集，再按文件名去重 */
  atts: DealLogAtt[]
  /** 相同内容自动合并后的条数（>1 显示 ×N） */
  n: number
  /**
   * 这个内容各次发生的日期（升序，含 `date`）。
   *
   * 合并行只显示最新日期会把「第一次是什么时候」抹掉——而时间轴恰恰是案件
   * 过往的唯一叙事入口。×N 因此带一份日期清单，点开就能看到每一次。
   */
  dates: string[]
}

/**
 * 时间轴按时间升序叙事（抽屉是倒序速览，这里是从头讲到现在）。
 * 相同内容的日志自动合并成一条（测试灌入的重复、短信重放）：条目落在组内
 * 最新一次的位置与时间、who 取最新，附件按 id 去重取并集——真实业务里
 * 同内容不同天的记录（如周期性进度）也只留最新一条叙事，×N 说明发生过几次。
 * 重放日志常带同名不同 id 的重复附件，附件再按文件名去重只展示一个。
 */
export function timelineEntries(c: DealCase): TimelineEntry[] {
  const out: TimelineEntry[] = []
  const byText = new Map<string, TimelineEntry>()
  for (const l of [...c.logs].reverse()) {
    const date = l.when.slice(0, 10)
    const exist = byText.get(l.text)
    if (exist) {
      exist.n += 1
      exist.date = date
      exist.dates.push(date)
      exist.who = l.who || exist.who
      const seenNames = new Set(exist.atts.map((a) => a.name))
      for (const a of l.atts) {
        if (seenNames.has(a.name)) continue
        seenNames.add(a.name)
        exist.atts.push(a)
      }
      exist.attN = exist.atts.length
      continue
    }
    const seenNames = new Set<string>()
    const atts: DealLogAtt[] = []
    for (const a of l.atts) {
      if (!seenNames.has(a.name)) {
        seenNames.add(a.name)
        atts.push(a)
      }
    }
    const entry: TimelineEntry = {
      key: 'L' + l.id,
      date,
      text: l.text,
      who: l.who,
      attN: atts.length,
      atts,
      n: 1,
      dates: [date],
    }
    byText.set(l.text, entry)
    out.push(entry)
  }
  return out
}
