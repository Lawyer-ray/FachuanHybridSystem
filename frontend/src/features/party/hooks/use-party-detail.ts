import { useCallback } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useParams } from 'react-router'

import { clientApi, getParty, getPartyRelations, updateParty } from '../api'
import type { PartyDetail, PartyWriteInput } from '../types'

/**
 * 当事人域的 query key 工厂。
 *
 * 第一段固定 `'party'`：将来列表 / 检索要按前缀批量失效时只写一次。
 * `detail` / `relations` / `history` 分三段，避免改档回写详情时把历史也顶掉。
 * 每个 key 都 `as const`：不写会被推成 string[]，invalidate 的精确匹配就失去类型约束。
 */
export const partyKeys = {
  detail: (id: number) => ['party', 'detail', id] as const,
  relations: (id: number) => ['party', 'relations', id] as const,
  history: (id: number, page: number) => ['party', 'history', id, page] as const,
}

/**
 * 当事人 360 的数据层：URL 里的 id 是唯一真相。
 *
 * 详情与关联面**并行两把 query**：详情供左卡与页头（含证件数组），关联面供右栏
 * 五个 tab 与删除守卫。两者失败口径分开但页面一起判错——只拿到一半时无法回答
 * 「能不能删 / 这个人是谁」，宁可直接给错误块也不渲染半张 360。
 *
 * 改档用 `PUT /clients/{id}`，后端是 `exclude_unset` 语义，所以 `patch` 只带脏字段；
 * 成功后用响应整包回写详情缓存（不重拉），另失效关联面：阵营一改，后端会把已挂
 * 合同里的「委托人」降级成「对方当事人」，右栏的合同角色必须跟着变。
 *
 * ═══ 为什么允许「外部给 id」 ═══
 * 360 页的 id 来自 URL；列表页的右侧抽屉（`PartyPreviewSheet`）**没有路由可依**——
 * 它是在原地打开某一行的速览，URL 仍然是 `/clients?...`（筛选与页码都在里面，不能被
 * 自己的 id 挤掉）。给一个可选的 `idOverride`，抽屉就能原样复用这层取数与改档逻辑，
 * 不必抄第二份「详情 + 关联」的 query 与失效规则。
 *
 * 不传 `idOverride` 时退回 URL：列表页没有 `:id`，`Number(undefined)` → NaN → `valid: false`，
 * 两把 query 都不会发。`valid` 只回答「这个 id 是不是一个能打开的人」，**不含**下面的开关。
 *
 * `enabled` 是抽屉的第二个开关（默认 true）。它不是性能开关：抽屉开着时 id 与 open 总是
 * 同时变，真正的收益是**关掉后不会被全局失效带着重取**（缓存与 key 都不动，退出动画期间
 * 仍能渲染完），也避免为了「停查」而把 id 置空、留下 `NaN` 缓存槽位。
 */
export function usePartyDetail(idOverride?: number, options: { enabled?: boolean } = {}) {
  const { id } = useParams<{ id: string }>()
  const partyId = idOverride ?? Number(id)
  // Number('12abc') 给 NaN、Number('') 给 0：非正整数一律当非法 id，别静默打开别人
  const valid = Number.isInteger(partyId) && partyId > 0
  /** 「能不能查」= id 合法 且 调用方没关掉（抽屉关闭） */
  const enabled = valid && (options.enabled ?? true)
  const queryClient = useQueryClient()

  const detail = useQuery({
    queryKey: partyKeys.detail(partyId),
    queryFn: ({ signal }) => getParty(partyId, signal),
    enabled,
  })

  const relations = useQuery({
    queryKey: partyKeys.relations(partyId),
    queryFn: ({ signal }) => getPartyRelations(partyId, signal),
    enabled,
  })

  const update = useMutation({
    mutationFn: (patch: Partial<PartyWriteInput>) => updateParty(partyId, patch),
    onSuccess: (next: PartyDetail, patch) => {
      queryClient.setQueryData(partyKeys.detail(partyId), next)
      // 只有身份类字段会改变关联面的读法（阵营一改，合同角色被后端降级）；
      // 改电话/住址不必重拉整块关系
      if (patch.is_our_client !== undefined || patch.client_type !== undefined) {
        void queryClient.invalidateQueries({ queryKey: partyKeys.relations(partyId) })
      }
      // 列表行是另一份投影（姓名 / 阵营 / 证件徽章 / 更新时间）：抽屉里改完档回到列表，
      // 行上还是旧值的话，用户会以为没保存。按前缀失效只重拉当前挂着的列表查询。
      void queryClient.invalidateQueries({ queryKey: ['party', 'list'] })
      // 变更历史同理：刚写进去的这条 diff 不失效就看不到（历史 tab 是懒加载的，
      // 没打开过就只是清空缓存，没有额外请求）。
      void queryClient.invalidateQueries({ queryKey: partyKeys.history(partyId, 1) })
    },
    onError: () => {
      /* 页面统一 toast；空 onError 是抑制全局 MutationCache 二次提示的标记 */
    },
  })

  /**
   * 硬删除（`DELETE /clients/{id}`）。
   *
   * 后端已有该端点，但 `api.ts` 在本批次是只读契约（由列表 lane 持有），
   * 所以与利冲预查同一取舍：在 feature 内部用同一个 `clientApi` 就近发一次。
   * 可删性由后端 `relations.deletable` 判定，页面只负责禁用按钮。
   */
  const remove = useMutation({
    // 后端 204 空体：ky 的 `.json()` 会对空串执行 JSON.parse 必抛 SyntaxError，只取响应本身
    mutationFn: async () => {
      await clientApi.delete(`clients/${partyId}`)
    },
    onSuccess: () => {
      // 列表是另一份投影（staleTime 60s）：不失效的话退回列表仍显示已删行与旧 facets
      void queryClient.invalidateQueries({ queryKey: ['party', 'list'] })
      // 本人详情 / 关联的旧缓存一并清掉，回访该 id 不再渲染已删当事人
      queryClient.removeQueries({ queryKey: partyKeys.detail(partyId) })
      queryClient.removeQueries({ queryKey: partyKeys.relations(partyId) })
    },
    onError: () => {
      /* 页面统一 toast；空 onError 是抑制全局 MutationCache 二次提示的标记 */
    },
  })

  const refetchDetail = detail.refetch
  const refetchRelations = relations.refetch

  const refetch = useCallback(async () => {
    await Promise.all([refetchDetail(), refetchRelations()])
  }, [refetchDetail, refetchRelations])

  return {
    id: partyId,
    valid,
    party: detail.data,
    relations: relations.data,
    isLoading: detail.isLoading || relations.isLoading,
    error: detail.error ?? relations.error,
    refetch,
    update,
    remove,
  }
}
