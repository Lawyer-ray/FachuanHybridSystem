import { useCallback, useEffect, useRef, useState } from 'react'

import type { PartyRole } from './NewClientPanel'

/**
 * 新建项目对话框的**当事人名册**：项目名里认出来的 + 律师手动加的，同住一张表。
 *
 * ═══ 为什么不能只从项目名解析（旧实现）═══
 * 旧版当事人完全由 `parseProjectName` 派生：名字里没写「甲诉乙」就一个当事人都没有，
 * 律师想立项后再补就只能先建空项目、再进项目页编辑——而**利冲是立项前最该看的一眼**，
 * 偏偏在那个时间点上什么都查不到。所以名册要能被手动增删改。
 *
 * ═══ 两条不会互相打架的规则 ═══
 * 1. **解析出的当事人自动进表，但只「新增」不改已有的**：律师把「乙实业」从对方改成
 *    委托人、或干脆删掉之后，项目名再怎么抖（改一个字就重算一次解析），都不能把手改的
 *    结果冲掉。删除记在 `dismissed` 里，改身份记在行上。
 * 2. **改名后认不出的自动行要消失**：把「甲诉乙」改成「甲诉丙」还留着乙，等于凭空多
 *    一个当事人——比少一个更难解释。所以只有 `auto` 行跟着项目名走，手动加的行不动。
 *
 * 手动加的行额外带 `clientId`（客户库点选 / 当场建档都必然有 id）；自动行没有，
 * 它的 id 由调用方拿「精确同名」的结果回填（见 `use-new-project-parties`）。
 */

export interface PartyExtraFields {
  entityType?: 'natural' | 'legal' | 'non_legal_org'
  idNumber?: string
  address?: string
  legalRepresentative?: string
}

export interface RosterParty extends PartyExtraFields {
  name: string
  /** 手动加的行必然有；自动行恒 null，展示前由上层的客户库回查结果补齐 */
  clientId: number | null
  role: PartyRole
  /** true = 律师手动加的行；自动行由项目名增删 */
  auto: boolean
  /** 律师改过身份后，客户档案回查不能再覆盖 */
  roleManual: boolean
}

export interface PartySlot {
  name: string
  /** 已有调用方显式给出身份时使用；仅从项目名解析的行不带 role */
  role?: PartyRole
}

export function usePartyRoster(parsedSlots: readonly PartySlot[]) {
  const [parties, setParties] = useState<RosterParty[]>([])
  /** 被律师删掉的名字：解析再算出同名时不许自己爬回来（手动添加会把这个名字解封） */
  const dismissed = useRef<Set<string>>(new Set())

  // 解析出的当事人进表：只补缺，不动已在表里的行（见文件头第 1 条规则）
  useEffect(() => {
    setParties((prev) => {
      const have = new Set(prev.map((p) => p.name))
      const added: RosterParty[] = parsedSlots
        .filter((slot) => !have.has(slot.name) && !dismissed.current.has(slot.name))
        .map((slot) => ({ name: slot.name, clientId: null, role: slot.role ?? 'PRINCIPAL', auto: true, roleManual: false }))
      return added.length > 0 ? [...prev, ...added] : prev
    })
  }, [parsedSlots])

  // 项目名改过之后，认不出的自动行消失（见文件头第 2 条规则）
  useEffect(() => {
    const names = new Set(parsedSlots.map((slot) => slot.name))
    setParties((prev) => {
      const next = prev.filter((p) => !p.auto || names.has(p.name))
      return next.length === prev.length ? prev : next
    })
  }, [parsedSlots])

  const addParty = useCallback(
    (input: { name: string; clientId: number | null; role?: PartyRole; roleManual?: boolean } & PartyExtraFields) => {
      const name = input.name.trim()
      if (!name) return
      // 律师亲手指定的这一方，删过一次也要能再加回来
      dismissed.current.delete(name)
      const extra: PartyExtraFields = {}
      if (input.entityType) extra.entityType = input.entityType
      if (input.idNumber) extra.idNumber = input.idNumber
      if (input.address) extra.address = input.address
      if (input.legalRepresentative) extra.legalRepresentative = input.legalRepresentative
      setParties((prev) => {
        const index = prev.findIndex((p) => p.name === name)
        if (index < 0) {
          return [
            ...prev,
            { name, clientId: input.clientId, role: input.role ?? 'PRINCIPAL', auto: false, roleManual: input.roleManual ?? false, ...extra },
          ]
        }
        const next = [...prev]
        const current = next[index]!
        const mayUpdateRole =
          input.role != null && (input.roleManual === true || (current.auto && !current.roleManual))
        next[index] = {
          ...current,
          ...extra,
          clientId: input.clientId ?? current.clientId,
          ...(mayUpdateRole ? { role: input.role } : {}),
          ...(input.roleManual === true ? { roleManual: true } : {}),
        }
        return next
      })
    },
    [],
  )

  const removeParty = useCallback((name: string) => {
    dismissed.current.add(name)
    setParties((prev) => prev.filter((p) => p.name !== name))
  }, [])

  const setAutoRole = useCallback((name: string, role: PartyRole) => {
    setParties((prev) => {
      let changed = false
      const next = prev.map((party) => {
        if (party.name !== name || !party.auto || party.roleManual || party.role === role) return party
        changed = true
        return { ...party, role }
      })
      return changed ? next : prev
    })
  }, [])

  const changeRole = useCallback((name: string, role: PartyRole) => {
    setParties((prev) => prev.map((p) => (p.name === name ? { ...p, role, roleManual: true } : p)))
  }, [])

  return { parties, addParty, removeParty, changeRole, setAutoRole }
}
