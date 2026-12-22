import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  PACK_PAGE_SIZE,
  deletePack,
  listMaterialPacks,
  listPackCounts,
  renamePack,
  setPackStatusRemote,
  uploadPack,
  type PackCounts,
} from '../api'
import { inboxCursorOf } from '../inbox/api'
import type { AssignInfo, PackStatus } from '../types'

/**
 * 材料包（manual_upload / client_upload 消息）的列表与 CRUD 动作。
 *
 * 文件名曾叫 `use-inbox`——里面一条收件箱逻辑都没有，全是材料包动作；而
 * `inbox/hooks/use-inbox.ts` 才是收件箱列表与已读。两个同名文件分居两目录，
 * 读代码的人每次都要先确认自己点开的是哪一个。
 */
export const PACKS_KEY = ['inbox', 'material-packs']

/**
 * 材料包列表（按三态页签分开缓存，keyset 游标分页）。
 *
 * 每页 50 条、游标是上一页最后一条的 `received_at|id`，与本页 `useInboxList`
 * 同一套约定；queryKey 不含 cursor（cursor 是 pageParam），翻页只追加 pages，
 * 不会把已加载的前页丢掉。不满一页即为末页（后端不额外回 total / has_more）。
 */
export function useMaterialPacks(status: PackStatus) {
  return useInfiniteQuery({
    queryKey: [...PACKS_KEY, status],
    queryFn: ({ pageParam, signal }) =>
      listMaterialPacks({ status, limit: PACK_PAGE_SIZE, cursor: pageParam }, signal),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (lastPage) =>
      lastPage.length < PACK_PAGE_SIZE ? undefined : inboxCursorOf(lastPage),
    staleTime: 30_000,
    // 收件箱是低频变化的慢数据（材料只在上传/判卷时才变），切回窗口不必重拉——
    // 有意偏离全站默认值（use-material-packs.dom.test.tsx 对此行为有断言），勿随手删
    refetchOnWindowFocus: false,
  })
}

/**
 * 材料包三态计数（页签角标）：走独立聚合接口，不能从分页列表推导——
 * 分页后 `pages.flat().length` 只是已加载的几页，切页签还会各算各的。
 * queryKey 放在 PACKS_KEY 前缀下，四个 mutation 失效 PACKS_KEY 时一并刷新。
 */
export function usePackCounts(): PackCounts {
  const { data } = useQuery({
    queryKey: [...PACKS_KEY, 'counts'],
    queryFn: ({ signal }) => listPackCounts(signal),
    staleTime: 30_000,
    refetchOnWindowFocus: false,
  })
  return data ?? { total: 0, todo: 0, done: 0, filed: 0 }
}

export function useCreatePack() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (files: File[]) => uploadPack(files),
    onSuccess: () => qc.invalidateQueries({ queryKey: PACKS_KEY }),
    // 错误统一由调用方 mutateAsync 的 catch 处理（toast 在那里弹）；置本地 onError
    // 是给全局 MutationCache 兜底的抑制标记——否则同一次失败会弹两个错误 toast
    onError: () => {
      /* 已由调用方处理，刻意留空 */
    },
  })
}

export function useJudgePack() {
  const qc = useQueryClient()
  const invalidate = () => qc.invalidateQueries({ queryKey: PACKS_KEY })
  const mut = useMutation({
    mutationFn: (v: { id: number; status: PackStatus; assign?: AssignInfo }) =>
      setPackStatusRemote(v.id, v.status, v.assign),
    onSuccess: invalidate,
    // 同 useCreatePack：错误在调用方 catch 里弹过，抑制全局兜底的重复 toast
    onError: () => {
      /* 已由调用方处理，刻意留空 */
    },
  })
  // 注意：react-query v5 每次渲染返回新的 mut 对象，这里没有（也无法）做引用稳定化；
  // 消费方不要把返回值直接放进依赖数组做「稳定引用」假设
  return { ...mut, invalidate }
}

export function useDeletePack() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: number) => deletePack(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: PACKS_KEY }),
    // 同 useCreatePack：错误在调用方 catch 里弹过，抑制全局兜底的重复 toast
    onError: () => {
      /* 已由调用方处理，刻意留空 */
    },
  })
}

export function useRenamePack() {
  const qc = useQueryClient()
  const invalidate = () => qc.invalidateQueries({ queryKey: PACKS_KEY })
  const mut = useMutation({
    mutationFn: (v: { id: number; subject: string }) => renamePack(v.id, v.subject),
    onSuccess: invalidate,
    // 同 useCreatePack：错误在调用方 catch 里弹过，抑制全局兜底的重复 toast
    onError: () => {
      /* 已由调用方处理，刻意留空 */
    },
  })
  return { ...mut, invalidate }
}
