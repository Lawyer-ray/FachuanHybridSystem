import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type InfiniteData,
} from '@tanstack/react-query'
import { toast } from 'sonner'

import { errMessage } from '@/lib/errors'
import {
  INBOX_COUNTS_KEY,
  INBOX_LIST_KEY,
  INBOX_PAGE_SIZE,
  RETURNED_FILINGS_KEY,
  archiveInboxMessage,
  confirmReturnedFiling,
  convertToPack,
  inboxCountsKey,
  inboxCursorOf,
  inboxListKey,
  listInbox,
  listInboxCounts,
  listReturnedFilings,
  setReadState,
  fileInboxMessageToCase,
  submitMessageToSms,
  type InboxCounts,
  type ListInboxParams,
} from '../api'
import type { InboxRow, InboxSourceFilter } from '../types'
import { refreshInboxList } from './refresh-inbox-list'

/**
 * 收件箱列表（keyset 游标分页，底部「加载更多」）。
 *
 * 为什么是 infinite query 而不是 `useQuery` 拉一页 200 条：收件箱持续增长，
 * 一次拉 200 行首屏就是 ~130 KB + 200 个行节点；而且返回的是裸数组、没有总数，
 * 「角标 / 未读」只能被截断成 200。改成每页 50 条、游标续取（后端按
 * (-received_at, -id) 严格向后），首屏只拉第一页，用户翻到哪算到哪。
 *
 * **queryKey 不变（inboxListKey，不含 cursor）**：cursor 是 pageParam，由 queryFn
 * 追加。放进 key 会让每次翻页都变成新的缓存槽，前一页被丢掉。
 *
 * staleTime 取 15s 而非全站默认：收件箱是「一小时内有几条新消息」的慢数据，
 * 但比 material-prep 的 30s 更短——法院送达看一眼就想确认有没有新的。
 * 切回窗口不重拉（与首页收件箱卡同口径），避免打断正在读的列表滚动位置。
 *
 * **不再用 `placeholderData: keepPreviousData`**：v5 的 keepPreviousData 在
 * infinite query 上会把上一档的旧 `data` 钉成 placeholder，新 key 的请求返回后页面
 * 仍显示旧列表（实测：切档后新响应 1 行、界面还是空）。切档时短暂回到骨架屏
 * 是可接受的代价，数据正确优先。
 */
export function useInboxList(params: ListInboxParams) {
  const limit = params.limit ?? INBOX_PAGE_SIZE
  return useInfiniteQuery({
    queryKey: inboxListKey(params),
    queryFn: ({ pageParam, signal }) => listInbox({ ...params, limit, cursor: pageParam }, signal),
    initialPageParam: undefined as string | undefined,
    // 本页不足 limit 条即末页（后端不额外回 total / has_more，少一次往返）。
    // 游标 = 最后一条的 received_at 原文 + id，后端按同一排序键向后取。
    getNextPageParam: (lastPage) => (lastPage.length < limit ? undefined : inboxCursorOf(lastPage)),
    staleTime: 15_000,
    refetchOnWindowFocus: false,
  })
}

/**
 * 收件箱计数（总数 + 未读）——页签角标与工具栏「未读」药丸共用。
 *
 * 不再从列表推导：分页后列表只有已加载的几页，`rows.length` 只是当前页数，
 * 用它当角标/未读数会随翻页变化、也永远看不到全量。走后端聚合接口（一次
 * count 查询，无行序列化），与列表共用 source_type / search 口径。
 *
 * 入参只收 source + search：**不收 unreadOnly**——未读数回答的是「当前筛选下
 * 有多少未读」，带上开关会自我坍缩。
 */
export function useInboxCounts(
  params: { source?: InboxSourceFilter; search?: string } = {},
): InboxCounts {
  const { data } = useQuery({
    queryKey: inboxCountsKey(params),
    queryFn: ({ signal }) => listInboxCounts(params, signal),
    staleTime: 15_000,
    refetchOnWindowFocus: false,
  })
  return data ?? { total: 0, unread: 0 }
}

/**
 * 标记已读 / 未读（乐观更新列表缓存 + 计数缓存）。
 *
 * 为什么乐观：点开一条消息就标已读，若等请求回来再改，未读色条会「卡一下才消失」。
 * 失败则回滚——已读态看着小事，但标错了会让律师以为漏看了某条法院文书。
 * 列表缓存现在是 InfiniteData（pages[]），必须按页 map，不能当扁平数组处理。
 */
export function useSetReadState() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, read }: { id: number; read: boolean }) => setReadState(id, read),
    onMutate: async ({ id, read }) => {
      // 取消在途的列表请求，否则乐观写入会被慢响应覆盖
      await qc.cancelQueries({ queryKey: INBOX_LIST_KEY })
      const snapshots = qc.getQueriesData<InfiniteData<InboxRow[]>>({ queryKey: INBOX_LIST_KEY })
      qc.setQueriesData<InfiniteData<InboxRow[]>>({ queryKey: INBOX_LIST_KEY }, (data) =>
        data
          ? {
              ...data,
              pages: data.pages.map((rows) =>
                rows.map((r) =>
                  r.id === id ? { ...r, is_read: read, read_at: read ? r.read_at ?? '' : null } : r,
                ),
              ),
            }
          : data,
      )
      // 同步调整计数缓存（未读数与已读态保持一致）；服务端返回后会自然收敛。
      const countSnapshots = qc.getQueriesData<InboxCounts>({ queryKey: INBOX_COUNTS_KEY })
      qc.setQueriesData<InboxCounts>({ queryKey: INBOX_COUNTS_KEY }, (counts) =>
        counts ? { ...counts, unread: Math.max(0, counts.unread + (read ? -1 : 1)) } : counts,
      )
      return { snapshots, countSnapshots }
    },
    // 乐观调整只是过渡：落盘后让计数缓存重拉一次，与服务端真值对齐
    // （多份计数缓存各自对应不同 source/search，乐观加减不可能每份都准）。
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: INBOX_COUNTS_KEY })
    },
    onError: (_e, _v, ctx) => {
      ctx?.snapshots?.forEach(([key, data]) => qc.setQueryData(key, data))
      ctx?.countSnapshots?.forEach(([key, data]) => qc.setQueryData(key, data))
    },
  })
}

/**
 * 转材料包。
 *
 * 成功后让收件箱列表与材料预处理列表都失效：前者要把这一行标成「已转」，
 * 后者要能看到新生成的材料包。
 *
 * 这里按 queryKey 前缀 ['inbox'] 失效而非 import material-prep 的 PACKS_KEY：
 * 前端规范禁止 feature 互引内部文件，而 PACKS_KEY 恰是 ['inbox','material-packs']，
 * 与本页的 INBOX_LIST_KEY=['inbox-list'] 共享 'inbox' 前缀。
 */
export function useConvertToPack() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: number) => convertToPack(id),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['inbox'] })
      void refreshInboxList(qc)
      void qc.invalidateQueries({ queryKey: INBOX_COUNTS_KEY })
      void qc.invalidateQueries({ queryKey: ['home-inbox'] })
    },
  })
}

/**
 * 提交短信流程（收件箱消息 → CourtSMS）。
 *
 * 成功后**不**失效任何查询，原因与 `useConvertToPack` 相反：转材料包会改列表行
 * （`converted_message_id`），提交短信则不改收件箱的任何字段——短信记录在 automation
 * 域，收件箱看不到它。失效列表只会白拉一次第一页，用户看不出区别。
 * 于是唯一的反馈是 toast，且必须按 `created` 分两种文案：命中幂等与新建都是 200，
 * 说成「已提交」会让人以为重复点击建了两条短信记录。
 */
/** 手动触发回传件归位（入队；结果去首页「机器人」看）。 */
export function useFileToCase() {
  return useMutation({
    mutationFn: (id: number) => fileInboxMessageToCase(id),
    onError: (error) => toast.error(errMessage(error, '发起存入卷宗失败')),
  })
}

/**
 * 当前页消息的回传件归位台账（收件箱行徽标 / 抽屉共用）。
 *
 * ``enabled: ids.length > 0``：空列表不请求。空页时发一条 `message_ids=` 的空请求
 * 只会白拉一次（后端把它当「不按消息过滤」，会把整本台账回回来）。
 * ids 进 queryKey：换一页 / 换搜索词就是另一批消息，不能复用上一页的结论。
 */
export function useReturnedFilings(messageIds: number[]) {
  return useQuery({
    queryKey: [...RETURNED_FILINGS_KEY, messageIds],
    queryFn: () => listReturnedFilings({ messageIds }),
    enabled: messageIds.length > 0,
    // 台账只会在「归位任务跑完」或「律师确认」时变，而确认后由 mutation 主动失效；
    // 30s 只是兜底（后台任务何时跑完前端并不知道）。
    staleTime: 30_000,
  })
}

/**
 * 人工指定案件或项目并归位（同步）。
 *
 * 目标二选一：`caseId`（案件）或 `contractId`（委托合同 = 项目）——非诉专项只有合同、
 * 没有案件，所以两者都得能传；具体发哪个键由 `confirmReturnedFiling` 决定（后端只收一个）。
 *
 * 成功文案带案件名：律师点的是「放进这个案子」，回显的必须是同一个案名，
 * 否则把材料塞错卷宗这件事在界面上完全看不出来。
 * 失效整片台账（前缀匹配到所有 ids）：行徽标与抽屉用的是不同 key（按页 / 按单条），
 * 只改缓存里的一条会漏掉另一处，抽屉里的「选案件并存入卷宗」按钮就永远不会消失。
 */
export function useConfirmReturnedFiling() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ filingId, caseId, contractId }: { filingId: number; caseId?: number; contractId?: number }) =>
      confirmReturnedFiling(filingId, { caseId, contractId }),
    onSuccess: (filing) => {
      // 回显的是**台账里的目标名**（案件名或项目名）：律师点的是「放进这个案子 / 项目」，
      // 这里显示成别的名字，等于把「塞错卷宗」这件事在界面上抹平了。
      toast.success(`已存入《${filing.case_name || '所选目标'}》卷宗`)
      void qc.invalidateQueries({ queryKey: RETURNED_FILINGS_KEY })
    },
    onError: (error) => toast.error(errMessage(error, '存入卷宗失败')),
  })
}

export function useSubmitToSms() {
  return useMutation({
    mutationFn: (id: number) => submitMessageToSms(id),
    onSuccess: (res) => {
      if (res.created) toast.success(`已提交短信处理（SMS #${res.sms_id}）`)
      else toast.info(`该消息已提交过（SMS #${res.sms_id}）`)
    },
    onError: (error) => toast.error(errMessage(error, '提交短信流程失败')),
  })
}

/**
 * 单条消息归档到本地文件夹（附件复制到来源根目录下新建的「日期-事由」文件夹）。
 *
 * 反馈全部在这里：按钮只负责转圈与禁点。文案必须按 `created` 分两种——
 * 命中幂等也是 200，都说成「已归档」会让人以为又建了一份副本。
 * 首次归档要 OCR + 问模型，10–40 秒，期间 pending 是唯一反馈，不能省。
 *
 * 成功不失效任何查询：归档不改收件箱行的任何可见字段（`InboxMessageOut` 没有
 * 已归档标记），失效只会白拉一次 200 行。与 `useSubmitToSms` 同口径。
 */
export function useArchiveMessage() {
  return useMutation({
    mutationFn: (id: number) => archiveInboxMessage(id),
    onSuccess: (res) => {
      if (res.created) toast.success(`已归档：${res.folder_name}`)
      else toast.info('这条消息已经归档过')
    },
    onError: (error) => toast.error(errMessage(error, '归档失败')),
  })
}
