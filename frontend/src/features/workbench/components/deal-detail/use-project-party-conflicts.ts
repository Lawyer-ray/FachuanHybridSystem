import { useCallback, useState } from 'react'

import { errMessage } from '@/lib/errors'

import { checkConflicts, type ConflictSide } from '../../api/conflict'
import type { ConflictLookup } from '../ConflictPanel'

export interface ProjectPartyTarget {
  name: string
  ours: boolean
}

/**
 * 项目详情页右栏「当事人」节的按需 OA 利冲复核。
 *
 * 与项目编辑页同口径：
 * - **不开页自动查**：存量项目已在立项时过 OA 审批，开页全量查会在 OA cookie 失效时
 *   制造大片噪音；仅在律师主动点击「利冲复核」时按我方/对方分侧调用
 *   `POST /api/v1/contracts/conflicts/check`。
 * - 每位当事人单独保留一份 `ConflictLookup`，便于徽标与详情栏按人核对。
 */
export function useProjectPartyConflicts(contractId: number) {
  const [lookups, setLookups] = useState<Record<string, ConflictLookup>>({})
  const [checking, setChecking] = useState(false)

  const checkOne = useCallback(
    async (name: string, ours: boolean): Promise<ConflictLookup> => {
      const key = name.trim()
      if (!key) {
        return { loading: false, result: null, error: null }
      }
      const side: ConflictSide = ours ? 'PRINCIPAL' : 'OPPOSING'
      setLookups((prev) => ({ ...prev, [key]: { loading: true, result: null, error: null } }))
      try {
        const result = await checkConflicts({ names: [key], side, contract_id: contractId })
        const done: ConflictLookup = { loading: false, result, error: null }
        setLookups((prev) => ({ ...prev, [key]: done }))
        return done
      } catch (e) {
        const failed: ConflictLookup = {
          loading: false,
          result: null,
          error: errMessage(e, '利冲预查没查成'),
        }
        setLookups((prev) => ({ ...prev, [key]: failed }))
        return failed
      }
    },
    [contractId],
  )

  const checkAll = useCallback(
    async (targets: ProjectPartyTarget[]): Promise<string | null> => {
      const seen = new Set<string>()
      const unique: ProjectPartyTarget[] = []
      for (const t of targets) {
        const name = t.name.trim()
        if (!name || seen.has(name)) continue
        seen.add(name)
        unique.push({ name, ours: t.ours })
      }
      if (unique.length === 0) return null
      setChecking(true)
      let firstAlert: string | null = null
      try {
        const settled = await Promise.all(
          unique.map(async (t) => ({ name: t.name, lookup: await checkOne(t.name, t.ours) })),
        )
        for (const item of settled) {
          const v = item.lookup.result?.verdict
          if (item.lookup.error || (v && v !== 'none')) {
            firstAlert = item.name
            break
          }
        }
        return firstAlert ?? unique[0]?.name ?? null
      } finally {
        setChecking(false)
      }
    },
    [checkOne],
  )

  const retry = useCallback(
    (name: string, ours: boolean) => {
      void checkOne(name, ours)
    },
    [checkOne],
  )

  return { lookups, checking, checkAll, retry }
}
