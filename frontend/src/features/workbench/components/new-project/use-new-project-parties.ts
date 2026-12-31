import { useCallback, useEffect, useMemo, useState } from 'react'
import { useQueries } from '@tanstack/react-query'

import { errMessage } from '@/lib/errors'

import { searchClientSuggestions } from '../../api/project-name'
import type { ClientPrefill, PartyClientHit } from '../../api'
import type { ConflictResultLike } from '../ConflictPanel'
import type { ConflictSide } from '../../api/conflict'
import type { PartyClientType } from '../party-picker/NewPartyDialog'
import type { CreateClientInput, PartyRole, ProjectPartyDraft } from './PartyChips'
import { usePartyConflicts } from './use-party-conflicts'
import { usePartyRoster, type PartySlot } from './use-party-roster'

/**
 * 新建项目对话框里「当事人」这一整块的编排：名册、客户库回查、利冲预查、三种添加方式。
 *
 * 拆出来的理由只有一个：对话框本体（`NewProjectDialog`）已经压在 350 行软红线上，
 * 再把这四件事塞回去就会越过 450 行硬红线；而它们彼此独立于「类型 / 代理阶段 / 收费」
 * 那几块，边界干净。
 *
 * ═══ 三条不伪造的规矩（与对话框文件头同一套）═══
 * 1. 没接 `onCheckConflicts` → 不查、不出徽标（不出现「无冲突」这种没查过的断言）；
 * 2. 没接 `onSearchPartyClients` / `onCreateClient` → 「添加当事人」整块不出现
 *    （点了也加不进来，不如不给入口）；
 * 3. 只有**完全同名**的客户档案才自动绑定（「张伟」≠「张伟建材」）。
 *
 * ═══ 手动加的三种来源，落到的都是同一张名册 ═══
 * | 入口 | 拿到的 id |
 * |---|---|
 * | 点客户库候选（`PartyPicker.onPick`） | 命中行自带的 id |
 * | 查企业（`onAddFromCompany`） | `existing_client` 命中的 id，或当场建档回的 id |
 * | 新增当事人弹窗（`onCreateManual`） | 当场建档回的 id |
 * 所以「添加」只影响名册，**不自己发创建项目的请求**；落库仍由容器在提交时一次完成。
 */
export function useNewProjectParties({
  parsedSlots,
  onCheckConflicts,
  onSearchPartyClients,
  onCreateClient,
}: {
  parsedSlots: readonly PartySlot[]
  onCheckConflicts?: (names: string[], side: ConflictSide) => Promise<ConflictResultLike>
  onSearchPartyClients?: (keyword: string) => Promise<PartyClientHit[]>
  onCreateClient?: (input: CreateClientInput) => Promise<{ id: number; name: string }>
}) {
  const { parties: roster, addParty, removeParty, changeRole, setAutoRole } = usePartyRoster(parsedSlots)
  /** 建档失败不抛给气泡外面的调用方（`PartyPicker` 的回调是同步签名），就地展示 */
  const [error, setError] = useState<string | null>(null)

  /** 项目名里认出的名字：只在「已建档 / 未建档」这件事上回查客户库（与 ProjectNameInput 共用缓存键） */
  const clientLookups = useQueries({
    queries: parsedSlots.map((slot) => ({
      queryKey: ['name-suggest', 'client', slot.name],
      queryFn: () => searchClientSuggestions(slot.name),
      staleTime: 60_000,
    })),
  })

  /** 当场建档回来的 id：chip 立刻从「未建档」变成已建档（客户库回查是旧数据） */
  const [createdIds, setCreatedIds] = useState<Record<string, number>>({})

  const matchedIds = useMemo(() => {
    const map: Record<string, number> = {}
    parsedSlots.forEach((slot, i) => {
      const hit = (clientLookups[i]?.data ?? []).find((row) => row.label === slot.name)
      if (hit?.id != null) map[slot.name] = hit.id
    })
    return map
  }, [parsedSlots, clientLookups])

  useEffect(() => {
    parsedSlots.forEach((slot, i) => {
      const hit = (clientLookups[i]?.data ?? []).find((row) => row.label === slot.name)
      const role = hit?.hint === '对方' ? 'OPPOSING' : hit?.hint === '我方' ? 'PRINCIPAL' : null
      if (role) setAutoRole(slot.name, role)
    })
  }, [parsedSlots, clientLookups, setAutoRole])

  /** 渲染 + 提交用的当事人：手动行自带 id，自动行的 id 由回查/建档结果补齐 */
  const parties = useMemo<ProjectPartyDraft[]>(
    () =>
      roster.map((party) => ({
        name: party.name,
        role: party.role,
        clientId: party.clientId ?? createdIds[party.name] ?? matchedIds[party.name] ?? null,
        ...(party.entityType ? { entityType: party.entityType } : {}),
        ...(party.idNumber ? { idNumber: party.idNumber } : {}),
        ...(party.address ? { address: party.address } : {}),
        ...(party.legalRepresentative ? { legalRepresentative: party.legalRepresentative } : {}),
      })),
    [roster, createdIds, matchedIds],
  )

  // 只把「名字 + 身份」交给利冲预查：客户库回查落地引起的 parties 重建不该重置防抖窗口
  // （与旧实现用 partySlots 而非带 clientId 的 parties 同一个理由）
  const conflictTargets = useMemo(() => roster.map((p) => ({ name: p.name, role: p.role })), [roster])
  const { conflicts, retry, oaLogin, retryAfterOaLogin } = usePartyConflicts({
    parties: conflictTargets,
    onCheckConflicts,
  })

  /**
   * 档案建好了：把 id 记在**那份当事人**名下。
   *
   * 键必须用 `partyName`（chip 上的名字）而不是 `created.name`：从 chip 上给法人建档时，
   * 客户档案落的是营业执照全称，和项目名里认出来的简称可以不一样（「某乙公司」vs
   * 「某乙有限公司」）。拿客户名当键，chip 会一直停在「未建档」。
   */
  const markClientCreated = useCallback((created: { name: string; id: number; partyName?: string }) => {
    setCreatedIds((prev) => ({ ...prev, [created.partyName ?? created.name]: created.id }))
  }, [])

  /**
   * 合同文件识别出的当事人：带身份和（已匹配到的）客户 id 一次性挂进名册。
   *
   * 走 `addParty` 而不是另一条路：同名行只会**补 id、改身份**，不会因为「项目名也认出了
   * 这个名字」而挂成两行；行是 `auto: false`，律师改项目名时它不会被自动清掉。
   */
  const applyParsed = useCallback(
    (
      list: ReadonlyArray<{
        name: string
        role?: PartyRole
        clientId: number | null
        entityType?: 'natural' | 'legal' | 'non_legal_org'
        idNumber?: string
        address?: string
        legalRepresentative?: string
      }>,
    ) => {
      for (const party of list) addParty(party)
    },
    [addParty],
  )

  /** 客户库点选：已有档案，直接把 id 挂进名册 */
  const addExisting = useCallback(
    (hit: PartyClientHit, selectedRole?: string) => {
      const archiveRole: PartyRole = hit.is_our_client ? 'PRINCIPAL' : 'OPPOSING'
      addParty({
        name: hit.name,
        clientId: hit.id,
        role: (selectedRole as PartyRole | undefined) ?? archiveRole,
        roleManual: true,
      })
    },
    [addParty],
  )

  /** 查企业后添加：库里已有同一信用代码的档案就直接挂，否则按工商档案建档再挂 */
  const addFromCompany = useCallback(
    async (input: { prefill: ClientPrefill; existingClientId: number | null; companyName: string; role: string }) => {
      const role = input.role as PartyRole
      setError(null)
      if (input.existingClientId != null) {
        addParty({ name: input.companyName, clientId: input.existingClientId, role, roleManual: true })
        return
      }
      if (!onCreateClient) return
      try {
        const created = await onCreateClient({
          name: input.prefill.name || input.companyName,
          client_type: 'legal',
          phone: input.prefill.phone ?? '',
          // 法人建档后端强制要法定代表人（`MISSING_LEGAL_REPRESENTATIVE`）：工商档案带回来的原样透传
          ...(input.prefill.legal_representative
            ? { legal_representative: input.prefill.legal_representative }
            : {}),
          ...(input.prefill.id_number ? { id_number: input.prefill.id_number } : {}),
          ...(input.prefill.address ? { address: input.prefill.address } : {}),
          role,
        })
        addParty({ name: created.name, clientId: created.id, role, roleManual: true })
      } catch (e) {
        setError(errMessage(e, '建档失败，可稍后在项目页补'))
      }
    },
    [addParty, onCreateClient],
  )

  /** 手动建档（自然人 / 法人 / 非法人组织）：建档成功再挂进名册 */
  const addManual = useCallback(
    async (input: {
      name: string
      clientType: PartyClientType
      legalRepresentative?: string
      legalRepresentativeIdNumber?: string
      idNumber?: string
      phone?: string
      address?: string
      role: string
    }) => {
      if (!onCreateClient) return
      setError(null)
      try {
        const created = await onCreateClient({
          name: input.name,
          client_type: input.clientType,
          phone: input.phone ?? '',
          ...(input.legalRepresentative ? { legal_representative: input.legalRepresentative } : {}),
          ...(input.legalRepresentativeIdNumber
            ? { legal_representative_id_number: input.legalRepresentativeIdNumber }
            : {}),
          ...(input.idNumber ? { id_number: input.idNumber } : {}),
          ...(input.address ? { address: input.address } : {}),
          role: input.role as PartyRole,
        })
        addParty({ name: created.name, clientId: created.id, role: input.role as PartyRole, roleManual: true })
      } catch (e) {
        setError(errMessage(e, '建档失败，可稍后在项目页补'))
      }
    },
    [addParty, onCreateClient],
  )

  /** 添加入口是否可用：两条副作用（检索客户库、建档）都接上才有意义 */
  const canAdd = onSearchPartyClients != null && onCreateClient != null

  return {
    parties,
    error,
    conflicts,
    retryConflict: retry,
    /** OA 登录态失效时自动弹扫码窗（与项目编辑页同一套利冲口径） */
    oaLogin,
    retryAfterOaLogin,
    addExisting,
    addFromCompany,
    addManual,
    /** 合同识别出的当事人整批进名册（见上方 `applyParsed`） */
    applyParsed,
    markClientCreated,
    changeRole,
    setAutoRole,
    removeParty,
    canAdd,
    searchPartyClients: onSearchPartyClients,
  }
}
