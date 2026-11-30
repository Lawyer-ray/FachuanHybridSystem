import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'

import { errMessage } from '@/lib/errors'
import {
  INBOX_LIST_KEY,
  archiveInboxMessage,
  convertToPack,
  inboxListKey,
  listInbox,
  setReadState,
  submitMessageToSms,
  type ListInboxParams,
} from '../api'
import type { InboxRow } from '../types'

/**
 * 收件箱列表。
 *
 * staleTime 取 15s 而非全站默认：收件箱是「一小时内有几条新消息」的慢数据，
 * 但比 material-prep 的 30s 更短——法院送达看一眼就想确认有没有新的。
 * 切回窗口不重拉（与首页收件箱卡同口径），避免打断正在读的列表滚动位置。
 *
 * placeholderData 取 keepPreviousData：切来源档位会把 source 放进 queryKey，
 * 新 key 初次请求期间 data 为空会让列表整块闪成 loading。保留上一档的数据
 * 直到新数据到达，切换才能连续不跳。配合 isPlaceholderData 可以降低透明度
 * 提示「正在换」，见 InboxView。
 */
export function useInboxList(params: ListInboxParams) {
  return useQuery({
    queryKey: inboxListKey(params),
    queryFn: () => listInbox(params),
    staleTime: 15_000,
    refetchOnWindowFocus: false,
    placeholderData: keepPreviousData,
  })
}

/**
 * 收件箱条数（一级页签角标用）。
 *
 * 走 `useInboxList({})` 而不是另发一条同名请求：params 归一后（见 `inboxListKey`）
 * 它与工具栏未读数、列表本体在「全部来源 / 无搜索 / 只看未读关」时是**同一个 key**，
 * 三者命中同一份缓存，页签数字与列表行数天然一致（不会出现「角标 12、列表 9」）。
 * 收件箱阶段没打开时它也负责把数据先拉回来，切过去就不必再等 loading。
 */
export function useInboxCounts(): number {
  const { data } = useInboxList({})
  return data?.length ?? 0
}

/**
 * 标记已读 / 未读（乐观更新列表缓存）。
 *
 * 为什么乐观：点开一条消息就标已读，若等请求回来再改，未读色条会「卡一下才消失」。
 * 失败则回滚——已读态看着小事，但标错了会让律师以为漏看了某条法院文书。
 */
export function useSetReadState() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, read }: { id: number; read: boolean }) => setReadState(id, read),
    onMutate: async ({ id, read }) => {
      // 取消在途的列表请求，否则乐观写入会被慢响应覆盖
      await qc.cancelQueries({ queryKey: INBOX_LIST_KEY })
      const snapshots = qc.getQueriesData<InboxRow[]>({ queryKey: INBOX_LIST_KEY })
      qc.setQueriesData<InboxRow[]>({ queryKey: INBOX_LIST_KEY }, (rows) =>
        rows?.map((r) => (r.id === id ? { ...r, is_read: read, read_at: read ? r.read_at ?? '' : null } : r)),
      )
      return { snapshots }
    },
    onError: (_e, _v, ctx) => {
      ctx?.snapshots?.forEach(([key, data]) => qc.setQueryData(key, data))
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
      void qc.invalidateQueries({ queryKey: INBOX_LIST_KEY })
      void qc.invalidateQueries({ queryKey: ['home-inbox'] })
    },
  })
}

/**
 * 提交短信流程（收件箱消息 → CourtSMS）。
 *
 * 成功后**不**失效任何查询，原因与 `useConvertToPack` 相反：转材料包会改列表行
 * （`converted_message_id`），提交短信则不改收件箱的任何字段——短信记录在 automation
 * 域，收件箱看不到它。失效列表只会白拉一次 200 行，用户看不出区别。
 * 于是唯一的反馈是 toast，且必须按 `created` 分两种文案：命中幂等与新建都是 200，
 * 说成「已提交」会让人以为重复点击建了两条短信记录。
 */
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
