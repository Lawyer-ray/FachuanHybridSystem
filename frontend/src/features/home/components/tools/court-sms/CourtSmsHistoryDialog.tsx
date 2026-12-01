import { useCallback, useMemo, useState } from 'react'
import { ChevronRight, FileText, History, RefreshCw, Trash2 } from 'lucide-react'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { format } from 'date-fns'

import {
  courtSmsHistoryKeys,
  deleteCourtSms,
  listCourtSms,
  retryCourtSms,
  type CourtSmsGroup,
  type CourtSmsListItem,
} from '../../../api'
import { cn } from '@/lib/utils'
import { errMessage } from '@/lib/errors'
import { Dialog, DialogContent } from '@/components/ui/dialog'
import { EmptyBlock, LoadingBlock } from '@/components/shared/AsyncState'
import { StatusBadge } from '@/components/shared/StatusBadge'
import type { Tone } from '@/lib/tone'
import { HistoryError } from '../history/HistoryError'
import { HISTORY_PAGE_SIZE, HistoryPager } from '../history/HistoryParts'
import { SMS_STATUS_LABEL } from './stages'

/** 状态 → 色档（需处理类显眼，进行中蓝，完成绿）。
 *  基础映射与 history/badges.ts 一致（completed 绿 / failed 红），只对本域特有的两个
 *  状态做**局部覆盖**：pending_manual（待人工处理 → 黄）、download_failed（下载失败 → 红）。
 *  不直接复用 history 的 badgeOf：它没这两个键，会落到蓝色兜底，视觉口径就变了。 */
const STATUS_TONE_OVERRIDE: Record<string, Tone> = {
  pending_manual: 'yellow',
  download_failed: 'red',
}
const STATUS_TONE: Record<string, Tone> = { completed: 'green', failed: 'red', ...STATUS_TONE_OVERRIDE }
const toneOf = (status: string): Tone => STATUS_TONE[status] ?? 'blue'

const GROUPS: { value: CourtSmsGroup; label: string }[] = [
  { value: 'needs_action', label: '需处理' },
  { value: 'completed', label: '已完成' },
  { value: 'all', label: '全部' },
]

/** 来源通道 → 短标签。手机转发器要显眼：它是唯一可能混进测试短信/验证码的通道。 */
const SOURCE_LABEL: Record<string, string> = {
  device_forwarder: '转发器',
  court_sms: '网页',
  inbox: '收件箱',
  materials: '材料',
}

/** 测试/自测短信的正文特征。转发器接好后 App 自己的「测试」按钮会发一条
 *  「恭喜您，该发送通道测试成功」，联调期也会有人手工发「【测试】…」，
 *  这些不该和真实送达混在"需处理"里。 */
const TEST_SMS_PATTERN = /测试|验证|恭喜您|SubId/i

const HIDE_TEST_KEY = 'court-sms-history:hide-test'

function readHideTest(): boolean {
  try {
    const raw = window.localStorage.getItem(HIDE_TEST_KEY)
    return raw === null ? true : raw === '1'
  } catch {
    // 隐私模式/禁用 storage：默认隐藏测试短信，不因为读不到设置就报错
    return true
  }
}

function writeHideTest(value: boolean): void {
  try {
    window.localStorage.setItem(HIDE_TEST_KEY, value ? '1' : '0')
  } catch {
    // 忽略：记忆失败不影响功能
  }
}

function Row({
  item,
  onPick,
  onDelete,
  onRetry,
  busy,
}: {
  item: CourtSmsListItem
  onPick: (id: number) => void
  onDelete: (id: number) => void
  onRetry: (id: number) => void
  busy: boolean
}) {
  // 行内二次确认：不叠第二层弹窗（同 EventDetailDialog 的口径），
  // 避免 Dialog 里再弹 DialogContent 导致焦点陷阱打架。
  const [confirming, setConfirming] = useState(false)
  const sourceLabel = item.source_channel ? SOURCE_LABEL[item.source_channel] : null
  const canRetry = item.status !== 'completed'

  return (
    <div className="group flex w-full items-start gap-1 border-b border-border px-4 py-2.5 transition-colors last:border-b-0 hover:bg-secondary/60">
      {/* 打开处理弹窗的主体区域：独立 button，行内动作按钮不能嵌在它里面（HTML 不允许 button 套 button） */}
      <button
        type="button"
        onClick={() => onPick(item.id)}
        className="flex min-w-0 flex-1 items-start gap-2.5 text-left"
      >
        <StatusBadge tone={toneOf(item.status)} className="mt-[2px]">
          {SMS_STATUS_LABEL[item.status] ?? item.status}
        </StatusBadge>
        <span className="min-w-0 flex-1">
          <span className="line-clamp-2 text-[12px] leading-snug text-foreground">{item.content}</span>
          <span className="mt-1 flex flex-wrap items-center gap-1.5 text-[10.5px] text-muted-foreground">
            <span>{format(new Date(item.received_at), 'MM-dd HH:mm')}</span>
            {item.sender && (
              <>
                <span>·</span>
                <span className="tabular-nums">{item.sender}</span>
              </>
            )}
            {sourceLabel && (
              <span
                className={cn(
                  'rounded px-1 py-[1px] text-[9.5px] leading-[14px]',
                  item.source_channel === 'device_forwarder'
                    ? 'bg-status-blue/10 text-status-blue'
                    : 'bg-secondary text-muted-foreground',
                )}
              >
                {sourceLabel}
              </span>
            )}
            {item.case_name && (
              <>
                <span>·</span>
                <span className="truncate">{item.case_name}</span>
              </>
            )}
            {item.has_documents && (
              <>
                <span>·</span>
                <FileText className="h-3 w-3 flex-none text-status-blue" />
              </>
            )}
          </span>
          {/* 待人工/失败的原因：没有它只能看到"待人工处理"四个字，无从下手 */}
          {item.error_message && (
            <span className="mt-0.5 line-clamp-1 block text-[10.5px] leading-snug text-status-red/80">
              {item.error_message}
            </span>
          )}
        </span>
        <ChevronRight className="mt-1 h-4 w-4 flex-none text-muted-foreground" />
      </button>

      {/* 行内动作：悬停/聚焦时显现（触屏上常显，pointer-coarse 对齐仓库既有口径） */}
      <div
        className={cn(
          'flex flex-none items-center gap-0.5 pl-1 opacity-0 transition-opacity',
          'group-hover:opacity-100 group-focus-within:opacity-100 pointer-coarse:opacity-100',
        )}
      >
        {confirming ? (
          <>
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                setConfirming(false)
                onDelete(item.id)
              }}
              className="rounded px-1.5 py-[3px] text-[10.5px] font-medium text-status-red hover:bg-status-red/10 disabled:opacity-50"
            >
              确认删除
            </button>
            <button
              type="button"
              onClick={() => setConfirming(false)}
              className="rounded px-1.5 py-[3px] text-[10.5px] text-muted-foreground hover:bg-secondary"
            >
              取消
            </button>
          </>
        ) : (
          <>
            {canRetry && (
              <button
                type="button"
                disabled={busy}
                title="重新处理"
                aria-label="重新处理"
                onClick={() => onRetry(item.id)}
                className="rounded p-1 text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground disabled:opacity-50"
              >
                <RefreshCw className={cn('h-3.5 w-3.5', busy && 'animate-spin')} />
              </button>
            )}
            <button
              type="button"
              disabled={busy}
              title="删除记录"
              aria-label="删除记录"
              onClick={() => setConfirming(true)}
              className="rounded p-1 text-muted-foreground transition-colors hover:bg-status-red/10 hover:text-status-red disabled:opacity-50"
            >
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          </>
        )}
      </div>
    </div>
  )
}

/**
 * 法院短信历史弹窗：分页浏览过往记录，按状态组筛选；
 * 点某条交给 onPick —— 由卡片把处理弹窗打开到该记录上（人工分配/重试/下载/复制都可用），
 * 这样不必再做独立的法院短信页面。
 *
 * 数据源就是 `GET /api/v1/automation/court-sms`（CourtSMS 表），
 * 与 /admin/automation/courtsms/ 完全同一批数据，不是另一份历史。
 */
export function CourtSmsHistoryDialog({
  open,
  onOpenChange,
  onPick,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  onPick: (smsId: number) => void
}) {
  const [group, setGroup] = useState<CourtSmsGroup>('needs_action')
  const [page, setPage] = useState(1)
  const [hideTest, setHideTest] = useState<boolean>(readHideTest)

  const queryClient = useQueryClient()

  const { data, isLoading, isError, error, refetch } = useQuery({
    queryKey: courtSmsHistoryKeys.page(group, page),
    queryFn: () => listCourtSms(group, page),
    enabled: open,
    staleTime: 10_000,
    // 翻页/切组时保留上一屏数据，避免列表闪「正在加载…」、弹窗高度跳动
    placeholderData: keepPreviousData,
  })

  const refresh = useCallback(() => {
    // 删除/重试都会改后端数据：把整组历史 key 失效，当前页与其它组一起刷新
    void queryClient.invalidateQueries({ queryKey: courtSmsHistoryKeys.all })
  }, [queryClient])

  const deleteMutation = useMutation({
    mutationFn: (id: number) => deleteCourtSms(id),
    onSuccess: refresh,
  })
  const retryMutation = useMutation({
    mutationFn: (id: number) => retryCourtSms(id),
    onSuccess: refresh,
  })

  const busyId = deleteMutation.isPending ? (deleteMutation.variables ?? null) : null
  const retryingId = retryMutation.isPending ? (retryMutation.variables ?? null) : null

  const items = useMemo(() => data?.items ?? [], [data])
  // 计数与列表同口径过滤：否则"73 条"里藏着 2 条测试短信，删完数字对不上
  const visible = useMemo(
    () => (hideTest ? items.filter((it) => !TEST_SMS_PATTERN.test(it.content)) : items),
    [items, hideTest],
  )
  const count = data?.count ?? 0
  const totalPages = Math.max(1, Math.ceil(count / HISTORY_PAGE_SIZE))

  const switchGroup = (g: CourtSmsGroup) => {
    setGroup(g)
    setPage(1)
  }

  const toggleHideTest = (next: boolean) => {
    setHideTest(next)
    writeHideTest(next)
  }

  const actionError = deleteMutation.isError
    ? errMessage(deleteMutation.error, '删除失败')
    : retryMutation.isError
      ? errMessage(retryMutation.error, '重新处理失败')
      : null

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="top-[46%] flex max-h-[80vh] flex-col gap-0 p-0 sm:max-w-[560px]">
        <div className="flex flex-none items-center gap-2.5 border-b border-border px-4 py-3 pr-10">
          <History className="h-4 w-4 flex-none text-muted-foreground" />
          <b className="text-[13.5px] font-semibold">历史短信</b>
          <span className="text-[11px] text-muted-foreground">{count} 条</span>
          <span className="flex-1" />
          <label className="flex cursor-pointer select-none items-center gap-1 text-[11px] text-muted-foreground">
            <input
              type="checkbox"
              checked={hideTest}
              onChange={(e) => toggleHideTest(e.target.checked)}
              className="h-3 w-3 accent-foreground"
            />
            隐藏测试
          </label>
          <div className="flex items-center gap-1">
            {GROUPS.map((g) => (
              <button
                key={g.value}
                type="button"
                onClick={() => switchGroup(g.value)}
                className={cn(
                  'rounded-[7px] px-2.5 py-[5px] text-[11.5px] font-medium transition-colors',
                  group === g.value
                    ? 'bg-foreground text-background'
                    : 'text-muted-foreground hover:bg-secondary hover:text-foreground',
                )}
              >
                {g.label}
              </button>
            ))}
          </div>
        </div>

        {actionError && (
          <div className="flex-none border-b border-border bg-status-red/10 px-4 py-1.5 text-[11px] text-status-red">
            {actionError}
          </div>
        )}

        <div className="min-h-0 flex-1 overflow-y-auto">
          {isError ? (
            <HistoryError error={errMessage(error, '历史短信加载失败')} onRetry={() => void refetch()} />
          ) : isLoading ? (
            <LoadingBlock text="正在加载…" />
          ) : visible.length === 0 ? (
            <EmptyBlock>{items.length > 0 ? '本页只剩测试短信（已隐藏，可取消「隐藏测试」查看）' : '这个筛选下没有记录'}</EmptyBlock>
          ) : (
            visible.map((it) => (
              <Row
                key={it.id}
                item={it}
                onPick={onPick}
                onDelete={(id) => deleteMutation.mutate(id)}
                onRetry={(id) => retryMutation.mutate(id)}
                busy={busyId === it.id || retryingId === it.id}
              />
            ))
          )}
        </div>

        {/* 分页底栏与其余三张工具卡的历史弹窗同款，复用 HistoryPager */}
        <HistoryPager page={page} totalPages={totalPages} onChange={setPage} />
      </DialogContent>
    </Dialog>
  )
}
