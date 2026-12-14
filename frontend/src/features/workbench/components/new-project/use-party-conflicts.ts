import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { errMessage } from '@/lib/errors'

import type { ConflictSide } from '../../api/conflict'
import { conflictSideOfRole, humanizeConflictReason } from '../../conflict-domain'
import type { ConflictLookup, ConflictResultLike } from '../ConflictPanel'
import type { PartyRole } from './NewClientPanel'

/**
 * 新建项目对话框的利冲预查：**名册里每一个当事人都查，一人一次**。
 *
 * ═══ 三条口径（与项目编辑页同一套利冲规则，别在这里另立一套）═══
 * 1. **立场由身份推出**，唯一实现在 `conflict-domain.conflictSideOfRole`：只有
 *    「对方当事人」是单独一侧，委托人 / 受益人算我方。两侧的名字绝不能合成一批——
 *    后端只能给一个口径，结论必错一半。所以按立场分别发请求。
 * 2. **缓存键是「立场 + 名字」，不是名字**。结论是相对立场的：把「乙实业」从对方改成
 *    委托人之后，上一次查出的「冲突」不能继续贴在 chip 上——那是另一个问题的答案。
 *    换了立场就是一次新查询（同一名字两侧各有各的结论）。
 * 3. **没查成 ≠ 没冲突**。失败（含后端降级成 `unknown`）一律照原样展示，绝不返回绿色
 *    「无冲突」；徽标与文案的映射在 `ConflictPanel` / `conflict-domain`，这里只管取数。
 *
 * ═══ 为什么一人一次，而不是同侧合成一批 ═══
 * 后端对**一批**名字只回一个合并结论（`decide` 取最严的那条命中）。于是一个当事人查出
 * 冲突，同侧另外几个人会一起被染成「冲突 N」——「明明是我自己的案件怎么会有利冲」多半
 * 就是这么来的。改成一人一次后，每枚徽标只代表它自己那个名字的结论；OA 侧的开销没有
 * 增加（服务端本来就是按名字逐个精确查）。
 *
 * ═══ 为什么要防抖 ═══
 * 项目名是一个字一个字打的，每敲一下都会重算当事人。600ms 没有新输入才真正发请求，
 * 且同一（立场, 名字）只发一次——否则打一行字要给 OA 打十几串串行精确查询。
 * 手动添加的当事人走的是同一条通道，加进来就进批次（不需要单独写一条查询路径）。
 */

/** 名字还在变的时候不发利冲请求；600ms 没有新输入才真正查一次 */
export const CONFLICT_DEBOUNCE_MS = 600

/** 少于两个字的名字不查：单字在 OA 里命中一堆无关案件，纯噪音 */
const MIN_NAME_LENGTH = 2

/**
 * 降级原因里出现这些词 = OA 登录态失效。它是唯一**有明确下一步**的降级（扫码登录），
 * 所以值得自动弹窗；其它降级（超时、网关报错）弹登录窗只会让人莫名其妙。
 */
const LOGIN_EXPIRED = /登录态|扫码|Cookie/i

export interface ConflictParty {
  name: string
  role: PartyRole
}

/** 缓存键：立场 + 名字（见文件头第 2 条） */
export function conflictKey(name: string, role: string): string {
  return `${conflictSideOfRole(role)}|${name.trim()}`
}

export function usePartyConflicts({
  parties,
  onCheckConflicts,
  debounceMs = CONFLICT_DEBOUNCE_MS,
}: {
  parties: readonly ConflictParty[]
  /** 没接后端就完全不查：不出现「无冲突」这种没查过的断言 */
  onCheckConflicts?: (names: string[], side: ConflictSide) => Promise<ConflictResultLike>
  debounceMs?: number
}) {
  const [lookups, setLookups] = useState<Record<string, ConflictLookup>>({})
  /** 已经发起过的（立场, 名字）：同一条不重复查，重查走 `retry` */
  const started = useRef<Record<string, true>>({})

  /** 待查清单：按立场分组只是为了先查我方、再查对方（顺序与缓存键无关） */
  const groups = useMemo(() => {
    const bySide = new Map<ConflictSide, string[]>()
    for (const party of parties) {
      const name = party.name.trim()
      if (name.length < MIN_NAME_LENGTH) continue
      const side = conflictSideOfRole(party.role)
      const names = bySide.get(side) ?? []
      if (!names.includes(name)) names.push(name)
      bySide.set(side, names)
    }
    return Array.from(bySide, ([side, names]) => ({ side, names }))
  }, [parties])

  /**
   * 因 OA 登录态失效而没查成的那一条：弹扫码登录窗，扫完自动重查。
   * 只提示一次（同一个 OA 登录态失效后反复弹窗，就变成了「弹窗→重查→弹窗」的死循环）。
   */
  const [oaLogin, setOaLogin] = useState<{ name: string; side: ConflictSide } | null>(null)
  const oaPrompted = useRef(false)

  const setLookup = useCallback((key: string, lookup: ConflictLookup) => {
    setLookups((prev) => ({ ...prev, [key]: lookup }))
  }, [])

  const run = useCallback(
    async (name: string, side: ConflictSide) => {
      if (!onCheckConflicts) return
      const target = name.trim()
      const key = `${side}|${target}`
      setLookup(key, { loading: true, result: null, error: null })
      try {
        // 一次只查一个名字：后端的合并结论是**按批**给的，同批的 chip 会共享一份结果，
        // 一个人命中冲突会让同侧其他人一起变红（见文件头「为什么一人一次」）
        const result = await onCheckConflicts([target], side)
        setLookup(key, { loading: false, result, error: null })
        if (result.verdict === 'unknown' && !oaPrompted.current) {
          const why = humanizeConflictReason(result.degraded_reason)
          if (LOGIN_EXPIRED.test(why)) {
            oaPrompted.current = true
            setOaLogin({ name: target, side })
          }
        }
      } catch (e) {
        setLookup(key, { loading: false, result: null, error: errMessage(e, '利冲预查没查成') })
      }
    },
    [onCheckConflicts, setLookup],
  )

  useEffect(() => {
    if (!onCheckConflicts) return
    const pending = groups
      .flatMap((g) =>
        g.names
          .filter((n) => !started.current[`${g.side}|${n}`])
          .map((name) => ({ side: g.side, name })),
      )
    if (pending.length === 0) return
    const timer = window.setTimeout(() => {
      // 先打标记再发请求：期间名字再变也不会对同一条重复发起
      for (const item of pending) {
        started.current[`${item.side}|${item.name}`] = true
        void run(item.name, item.side)
      }
    }, debounceMs)
    return () => window.clearTimeout(timer)
  }, [groups, onCheckConflicts, run, debounceMs])

  /**
   * 对外只给**当前立场**下的结论：换了身份就该是一枚新徽标（查询中 / 新结论 / 没查成），
   * 上一立场的结论不许就近复用（文件头第 2 条）。
   */
  const conflicts = useMemo(() => {
    const map: Record<string, ConflictLookup> = {}
    for (const party of parties) {
      const name = party.name.trim()
      const hit = lookups[conflictKey(name, party.role)]
      if (hit) map[name] = hit
    }
    return map
  }, [parties, lookups])

  const retry = useCallback(
    (name: string, role: PartyRole) => {
      const target = name.trim()
      started.current[`${conflictSideOfRole(role)}|${target}`] = true
      void run(target, conflictSideOfRole(role))
    },
    [run],
  )

  /** 关掉扫码窗（窗口不跟着关：律师可能正在扫） */
  const dismissOaLogin = useCallback(() => setOaLogin(null), [])

  /** 扫码成功后重查刚才那一条：直调 `run`，不经过防抖（人已经在等了） */
  const retryAfterOaLogin = useCallback(() => {
    const target = oaLogin
    setOaLogin(null)
    if (target) void run(target.name, target.side)
  }, [oaLogin, run])

  return { conflicts, retry, oaLogin, dismissOaLogin, retryAfterOaLogin }
}
