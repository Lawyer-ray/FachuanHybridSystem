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
 */
export function usePartyDetail() {
  const { id } = useParams<{ id: string }>()
  const partyId = Number(id)
  // Number('12abc') 给 NaN、Number('') 给 0：非正整数一律当非法 id，别静默打开别人
  const valid = Number.isInteger(partyId) && partyId > 0
  const queryClient = useQueryClient()

  const detail = useQuery({
    queryKey: partyKeys.detail(partyId),
    queryFn: ({ signal }) => getParty(partyId, signal),
    enabled: valid,
  })

  const relations = useQuery({
    queryKey: partyKeys.relations(partyId),
    queryFn: ({ signal }) => getPartyRelations(partyId, signal),
    enabled: valid,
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
    mutationFn: () => clientApi.delete(`clients/${partyId}`).json<void>(),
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
