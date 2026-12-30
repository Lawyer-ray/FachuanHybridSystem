/**
 * 小工具页 · 企业信用报告（GSXT）块。
 *
 * 链路（对接 `apps/client/api/client_gsxt_api.py`，PR #1135）：
 *   选当事人（复用 IdentityMergeBlock 同款列表检索 listParties + 防抖）
 *   → 列出该当事人最近的 GSXT 任务（GET clients/{id}/gsxt-reports，选中才发）
 *   → 「获取企业信用报告」提交 POST clients/{id}/gsxt-takeover（无头远程接管），
 *   成功后打开 BrowserTakeoverDialog(sessionId) 让律师在网页内过极验/点发送报告，
 *   后端在同一条无头会话里自动推进到 WAITING_EMAIL；关闭弹窗后刷新列表 + toast；
 *   错误用 errMessage 透出后端可读 message（如 400 GSXT_CREDENTIAL_MISSING 的
 *   「未找到国家企业信用信息公示系统账号，请先在账号密码管理中添加」）。
 *
 * 仅 `client_type === 'legal'` 可提交（后端同样校验）；其余主体类型按钮禁用并说明。
 * 报告链接是受保护媒体 URL（`/media/...`），经 60 秒一次性下载票据在新窗口打开。
 */

import { useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { format } from 'date-fns'
import { FileText, UserRound } from 'lucide-react'
import { toast } from 'sonner'

import { clientDetail } from '@/app/paths'
import { Button } from '@/components/ui/button'
import { ErrorBlock, LoadingBlock } from '@/components/shared/AsyncState'
import { StatusBadge, type Tone } from '@/components/shared/StatusBadge'
import { BrowserTakeoverDialog } from '@/features/browser-takeover'
import {
  EMPTY_FILTER,
  listParties,
  type PartyListItem,
} from '@/features/party'
import { useDebouncedValue } from '@/hooks/use-debounced-value'
import { withDownloadTicket } from '@/lib/download-ticket'
import { errMessage } from '@/lib/errors'
import { listGsxtReports, startGsxtTakeover, type GsxtReportTask } from '../api/gsxt'
import { PANEL } from '../ui'

const SEARCH_DEBOUNCE_MS = 250
const NON_LEGAL_HINT = '仅法人/非法人组织当事人支持获取企业信用报告'

/** 后端 GsxtReportStatus → StatusBadge tone */
const STATUS_TONE: Record<string, Tone> = {
  pending: 'neutral',
  waiting_captcha: 'yellow',
  waiting_email: 'yellow',
  success: 'green',
  failed: 'red',
}

function statusTone(status: string): Tone {
  return STATUS_TONE[status] ?? 'neutral'
}

function formatTime(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return format(d, 'yyyy-MM-dd HH:mm')
}

/** 任务列表一行：状态徽标 + 时间 + 有报告时「查看报告」 */
function TaskRow({ task }: { task: GsxtReportTask }) {
  const [opening, setOpening] = useState(false)
  const inFlight = useRef(false)

  const openReport = () => {
    if (!task.report_url || inFlight.current) return
    inFlight.current = true
    setOpening(true)
    void (async () => {
      try {
        const signed = await withDownloadTicket(task.report_url as string)
        if (signed === task.report_url) {
          throw new Error('未取到下载票据，登录状态可能已失效，请刷新后重试')
        }
        window.open(signed, '_blank', 'noopener,noreferrer')
      } catch (e) {
        toast.error(errMessage(e, '打开报告失败，请稍后重试'))
      } finally {
        inFlight.current = false
        setOpening(false)
      }
    })()
  }

  return (
    <li className="flex flex-wrap items-center gap-x-2 gap-y-1 px-3 py-2">
      <StatusBadge tone={statusTone(task.status)} size="xs">
        {task.status_display || task.status}
      </StatusBadge>
      <span className="text-meta text-muted-foreground tabular-nums">{formatTime(task.created_at)}</span>
      {task.has_report && task.report_url ? (
        <a
          href={task.report_url}
          target="_blank"
          rel="noreferrer"
          aria-disabled={opening}
          onClick={(e) => {
            // 受保护媒体：JWT 在 localStorage，裸 <a href> 带不上 Authorization（安全审计 M-2）；
            // 拦截默认导航，换 60 秒一次性下载票据后新窗口打开。
            e.preventDefault()
            openReport()
          }}
          className="ml-auto flex-none text-meta text-secondary-foreground underline underline-offset-2 hover:text-foreground aria-disabled:pointer-events-none aria-disabled:opacity-50"
        >
          {opening ? '打开中…' : '查看报告'}
        </a>
      ) : null}
    </li>
  )
}

export function GsxtReportBlock() {
  const queryClient = useQueryClient()
  const [keyword, setKeyword] = useState('')
  const debouncedKeyword = useDebouncedValue(keyword.trim(), SEARCH_DEBOUNCE_MS)
  const [party, setParty] = useState<PartyListItem | null>(null)
  const [submitError, setSubmitError] = useState('')
  const [takeover, setTakeover] = useState<{ sessionId: string; url: string } | null>(null)

  const searchQuery = useQuery({
    queryKey: ['tools-gsxt-party-search', debouncedKeyword],
    queryFn: ({ signal }) => listParties({ ...EMPTY_FILTER, keyword: debouncedKeyword, page: 1 }, signal),
    enabled: debouncedKeyword.length > 0 && party === null,
    staleTime: 30_000,
  })

  const reportsKey = ['tools-gsxt-reports', party?.id] as const
  const reportsQuery = useQuery({
    queryKey: reportsKey,
    queryFn: () => listGsxtReports(party!.id),
    enabled: party !== null,
    staleTime: 15_000,
    // 存在等待中/等待收件任务时每 5s 续拉，接管弹窗关闭后能尽快看到状态变化
    refetchInterval: (query) => {
      const rows = query.state.data ?? []
      return rows.some((t) => t.status === 'waiting_captcha' || t.status === 'waiting_email' || t.status === 'pending')
        ? 5_000
        : false
    },
  })

  const submit = useMutation({
    mutationFn: (clientId: number) => startGsxtTakeover(clientId),
    onSuccess: (res) => {
      setSubmitError('')
      setTakeover({ sessionId: res.session_id, url: res.url })
      toast.success('已打开远程接管，请在弹窗内完成验证码/点击发送')
      void queryClient.invalidateQueries({ queryKey: ['tools-gsxt-reports', party?.id] })
    },
    onError: (e) => {
      const message = errMessage(e, '启动远程接管失败，请稍后重试')
      setSubmitError(message)
      toast.error(message)
    },
  })

  const candidates = searchQuery.data?.items ?? []
  const isLegal = party?.client_type === 'legal'
  const busy = submit.isPending

  const selectParty = (next: PartyListItem) => {
    setParty(next)
    setKeyword('')
    setSubmitError('')
    submit.reset()
  }

  const onSubmit = () => {
    if (!party || !isLegal || busy) return
    setSubmitError('')
    submit.mutate(party.id)
  }

  return (
    <section className={`${PANEL} overflow-hidden`} aria-label="企业信用报告">
      <div className="flex items-center gap-2 px-4 pt-[15px] pb-1">
        <FileText className="size-3.5 flex-none text-muted-foreground" aria-hidden />
        <b className="text-body font-semibold">企业信用报告（GSXT）</b>
        <span className="min-w-0 truncate text-meta text-muted-foreground">国家企业信用信息公示系统</span>
      </div>

      <div className="flex flex-col gap-3 px-4 pt-2 pb-4">
        {/* 1. 选当事人（可搜索；选中后拉该当事人的最近任务） */}
        <div className="flex flex-col gap-1.5">
          <div className="flex items-center justify-between gap-2">
            <span className="text-small font-medium text-foreground">选择当事人</span>
            {party ? (
              <button
                type="button"
                className="text-meta text-secondary-foreground underline underline-offset-2 hover:text-foreground"
                onClick={() => {
                  setParty(null)
                  setSubmitError('')
                }}
              >
                换人
              </button>
            ) : null}
          </div>

          {party ? (
            <div className="flex flex-wrap items-center gap-2 rounded-card border border-border-light bg-secondary/30 px-2.5 py-2">
              <UserRound className="size-3.5 flex-none text-muted-foreground" aria-hidden />
              <span className="min-w-0 truncate text-small font-[560] text-foreground">{party.name}</span>
              <span className="text-meta text-muted-foreground">
                {party.client_type === 'legal' ? '法人' : party.client_type === 'non_legal_org' ? '非法人组织' : '自然人'}
              </span>
              <a
                href={clientDetail(party.id)}
                target="_blank"
                rel="noreferrer"
                className="ml-auto text-meta text-secondary-foreground underline underline-offset-2 hover:text-foreground"
              >
                打开档案
              </a>
            </div>
          ) : (
            <div className="flex flex-col gap-1.5">
              <input
                type="text"
                aria-label="搜索当事人"
                value={keyword}
                onChange={(e) => setKeyword(e.target.value)}
                placeholder="搜索姓名 / 电话 / 证件号"
                className="h-8 w-full rounded-card border border-input bg-background px-2.5 text-small text-foreground outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px]"
              />
              {debouncedKeyword ? (
                searchQuery.isLoading ? (
                  <p className="text-meta text-muted-foreground">检索中…</p>
                ) : candidates.length > 0 ? (
                  <ul className="max-h-40 divide-y divide-border-light overflow-y-auto rounded-card border border-border-light">
                    {candidates.slice(0, 8).map((item) => (
                      <li key={item.id}>
                        <button
                          type="button"
                          className="flex w-full items-center gap-2 px-2.5 py-1.5 text-left hover:bg-secondary"
                          onClick={() => selectParty(item)}
                        >
                          <span className="min-w-0 flex-1 truncate text-small text-foreground">{item.name}</span>
                          <span className="flex-none text-meta text-muted-foreground">
                            {item.client_type === 'legal' ? '法人' : item.client_type === 'non_legal_org' ? '非法人组织' : '自然人'}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-meta text-muted-foreground">没有匹配的当事人</p>
                )
              ) : null}
            </div>
          )}
        </div>

        {/* 2. 提交按钮 + 非 legal 提示 */}
        {party ? (
          <div className="flex flex-col gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                size="sm"
                disabled={!isLegal || busy}
                onClick={onSubmit}
              >
                {busy ? '提交中…' : '获取企业信用报告'}
              </Button>
              {!isLegal ? (
                <span className="text-meta text-muted-foreground">{NON_LEGAL_HINT}</span>
              ) : null}
            </div>
            {submitError ? (
              <p
                role="alert"
                className="rounded-card border border-destructive/25 bg-destructive/5 px-3 py-2 text-small text-destructive"
              >
                {submitError}
              </p>
            ) : null}

            {/* 3. 最近任务列表 */}
            <div className="flex flex-col gap-1.5">
              <span className="text-meta text-muted-foreground">最近任务</span>
              {reportsQuery.isLoading ? (
                <LoadingBlock size="sm" text="正在加载报告任务…" className="justify-start py-1.5" />
              ) : reportsQuery.error ? (
                <ErrorBlock
                  error={reportsQuery.error}
                  onRetry={() => void reportsQuery.refetch()}
                  fallback="加载报告任务失败"
                  className="px-3 py-2 text-left"
                />
              ) : (reportsQuery.data ?? []).length === 0 ? (
                <p className="text-meta text-muted-foreground">暂无企业信用报告任务</p>
              ) : (
                <ul className="divide-y divide-border-light overflow-hidden rounded-card border border-border-light">
                  {(reportsQuery.data ?? []).map((task) => (
                    <TaskRow key={task.id} task={task} />
                  ))}
                </ul>
              )}
            </div>
          </div>
        ) : (
          <p className="text-meta leading-[1.6] text-muted-foreground">
            先搜索并选中一位法人当事人，再获取国家企业信用信息公示系统报告；历史任务会在选中后列出。
          </p>
        )}
      </div>
      {takeover ? (
        <BrowserTakeoverDialog
          open
          url={takeover.url}
          sessionId={takeover.sessionId}
          onClose={() => {
            setTakeover(null)
            void queryClient.invalidateQueries({ queryKey: ['tools-gsxt-reports', party?.id] })
          }}
        />
      ) : null}
    </section>
  )
}
