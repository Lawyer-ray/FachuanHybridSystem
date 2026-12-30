/**
 * 小工具页 · 快递查询（EMS / 顺丰）块。
 *
 * 链路（对接 `apps/express_query/api.py`，前缀 `/api/v1/express-query`）：
 *   选承运商（顺丰 / EMS）→ 查看该承运商登录态（GET sessions）
 *   → 未登录时点「扫码登录（远程接管）」：POST login-takeover 拿 session_id，
 *     打开 BrowserTakeoverDialog(sessionId) 让律师在网页内扫码；扫码成功后后端
 *     自动落盘 storage_state.json、标记会话 active 并关闭接管会话，关闭弹窗时
 *     刷新 sessions & tasks；
 *   → 输入单号点「查询」：POST tasks 建任务入队（后端无头自动查 PDF），成功刷新列表；
 *     未登录时后端 400 `EXPRESS_LOGIN_REQUIRED`，展示可读文案「请先扫码登录顺丰/EMS」；
 *   → 任务列表：状态徽标 + 承运商 + 单号 + 时间；success 且有 result_url 时「查看结果 PDF」
 *     链路是受保护媒体 URL（`/media/...`），经 60 秒一次性下载票据在新窗口打开；
 *     有 querying/pending 任务时每 5s 续拉。
 */

import { useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { format } from 'date-fns'
import { Truck } from 'lucide-react'
import { toast } from 'sonner'

import { ErrorBlock, LoadingBlock } from '@/components/shared/AsyncState'
import { StatusBadge, type Tone } from '@/components/shared/StatusBadge'
import { Button } from '@/components/ui/button'
import { BrowserTakeoverDialog } from '@/features/browser-takeover'
import { withDownloadTicket } from '@/lib/download-ticket'
import { errMessage } from '@/lib/errors'
import {
  createExpressTask,
  listExpressSessions,
  listExpressTasks,
  startExpressLoginTakeover,
  type ExpressCarrier,
  type ExpressSessionStatus,
  type ExpressTask,
} from '../api/express'
import { PANEL } from '../ui'

const CARRIERS: ReadonlyArray<{ value: ExpressCarrier; label: string }> = [
  { value: 'sf', label: '顺丰' },
  { value: 'ems', label: 'EMS' },
]

const CARRIER_LABEL: Record<string, string> = { sf: '顺丰', ems: 'EMS' }

/** 后端任务状态 → StatusBadge tone */
const TASK_STATUS_TONE: Record<string, Tone> = {
  pending: 'neutral',
  ocr_parsing: 'blue',
  waiting_login: 'yellow',
  querying: 'blue',
  success: 'green',
  failed: 'red',
}

const TASK_STATUS_LABEL: Record<string, string> = {
  pending: '待处理',
  ocr_parsing: 'OCR识别中',
  waiting_login: '等待登录',
  querying: '查询中',
  success: '成功',
  failed: '失败',
}

/** 会话状态 → StatusBadge tone */
const SESSION_TONE: Record<string, Tone> = {
  empty: 'neutral',
  active: 'green',
  expired: 'red',
}

function taskTone(status: string): Tone {
  return TASK_STATUS_TONE[status] ?? 'neutral'
}

function taskStatusLabel(task: ExpressTask): string {
  return TASK_STATUS_LABEL[task.status] ?? task.status
}

function sessionTone(session: ExpressSessionStatus | undefined): Tone {
  if (!session) return 'neutral'
  if (session.status === 'active' && !session.has_storage_state) return 'yellow'
  return SESSION_TONE[session.status] ?? 'neutral'
}

function sessionLabel(session: ExpressSessionStatus | undefined): string {
  if (!session) return '未登录'
  if (session.status === 'active' && !session.has_storage_state) return '需重新扫码'
  return session.status_display || session.status
}

function formatTime(iso: string | null): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return format(d, 'yyyy-MM-dd HH:mm')
}

/** 任务列表一行：状态徽标 + 承运商 + 单号 + 时间 + 结果 PDF 链接 */
function TaskRow({ task }: { task: ExpressTask }) {
  const [opening, setOpening] = useState(false)
  const inFlight = useRef(false)
  const resultUrl = task.result_url

  const openResult = () => {
    if (!resultUrl || inFlight.current) return
    inFlight.current = true
    setOpening(true)
    void (async () => {
      try {
        const signed = await withDownloadTicket(resultUrl)
        if (signed === resultUrl) {
          throw new Error('未取到下载票据，登录状态可能已失效，请刷新后重试')
        }
        window.open(signed, '_blank', 'noopener,noreferrer')
      } catch (e) {
        toast.error(errMessage(e, '打开结果 PDF 失败，请稍后重试'))
      } finally {
        inFlight.current = false
        setOpening(false)
      }
    })()
  }

  return (
    <li className="flex flex-wrap items-center gap-x-2 gap-y-1 px-3 py-2">
      <StatusBadge tone={taskTone(task.status)} size="xs" title={task.error_message || undefined}>
        {taskStatusLabel(task)}
      </StatusBadge>
      <span className="text-meta font-medium text-secondary-foreground">
        {CARRIER_LABEL[task.carrier_type] ?? task.carrier_type}
      </span>
      <span className="text-meta text-foreground tabular-nums">{task.tracking_number || '—'}</span>
      <span className="text-meta text-muted-foreground tabular-nums">{formatTime(task.created_at)}</span>
      {task.status === 'waiting_login' ? (
        <span className="text-meta text-status-yellow-fg">请先扫码登录该承运商</span>
      ) : null}
      {task.status === 'failed' && task.error_message ? (
        <span className="min-w-0 max-w-[220px] truncate text-meta text-destructive" title={task.error_message}>
          {task.error_message}
        </span>
      ) : null}
      {task.status === 'success' && resultUrl ? (
        <a
          href={resultUrl}
          target="_blank"
          rel="noreferrer"
          aria-disabled={opening}
          onClick={(e) => {
            // 受保护媒体：JWT 在 localStorage，裸 <a href> 带不上 Authorization（安全审计 M-2）；
            // 拦截默认导航，换 60 秒一次性下载票据后新窗口打开。
            e.preventDefault()
            openResult()
          }}
          className="ml-auto flex-none text-meta text-secondary-foreground underline underline-offset-2 hover:text-foreground aria-disabled:pointer-events-none aria-disabled:opacity-50"
        >
          {opening ? '打开中…' : '查看结果 PDF'}
        </a>
      ) : null}
    </li>
  )
}

export function ExpressQueryBlock() {
  const queryClient = useQueryClient()
  const [carrier, setCarrier] = useState<ExpressCarrier>('sf')
  const [tracking, setTracking] = useState('')
  const [submitError, setSubmitError] = useState('')
  const [takeover, setTakeover] = useState<{ sessionId: string; url: string } | null>(null)

  const sessionsQuery = useQuery({
    queryKey: ['tools-express-sessions'],
    queryFn: () => listExpressSessions(),
    staleTime: 15_000,
  })

  const tasksQuery = useQuery({
    queryKey: ['tools-express-tasks'],
    queryFn: () => listExpressTasks(),
    staleTime: 10_000,
    // 有查询中/待处理任务时每 5s 续拉，结果出来后尽快看到 success + result_url
    refetchInterval: (query) => {
      const rows = query.state.data ?? []
      return rows.some((t) => t.status === 'querying' || t.status === 'pending') ? 5_000 : false
    },
  })

  const sessions = sessionsQuery.data ?? []
  const currentSession = sessions.find((s) => s.carrier_type === carrier)
  const loggedIn = Boolean(currentSession?.status === 'active' && currentSession.has_storage_state)

  const loginMutation = useMutation({
    mutationFn: (next: ExpressCarrier) => startExpressLoginTakeover(next),
    onSuccess: (res) => {
      setSubmitError('')
      setTakeover({ sessionId: res.session_id, url: res.url })
      toast.success('已打开远程接管，请在弹窗内扫码登录')
    },
    onError: (e) => {
      const message = errMessage(e, '启动扫码登录失败，请稍后重试')
      setSubmitError(message)
      toast.error(message)
    },
  })

  const createMutation = useMutation({
    mutationFn: (input: { carrier: ExpressCarrier; trackingNumber: string }) =>
      createExpressTask(input.carrier, input.trackingNumber),
    onSuccess: (task) => {
      setSubmitError('')
      setTracking('')
      toast.success(`已提交查询：${CARRIER_LABEL[task.carrier_type] ?? task.carrier_type} ${task.tracking_number}`)
      void queryClient.invalidateQueries({ queryKey: ['tools-express-tasks'] })
    },
    onError: (e) => {
      const message = errMessage(e, '提交查询失败，请稍后重试')
      setSubmitError(message)
      toast.error(message)
    },
  })

  const busy = createMutation.isPending
  const loginBusy = loginMutation.isPending

  const onSubmit = () => {
    const value = tracking.trim()
    if (!value || busy) return
    if (!loggedIn) {
      // 仍交给后端校验（400 EXPRESS_LOGIN_REQUIRED 带可读文案），这里只做即时提示
      toast.warning('请先点击「扫码登录（远程接管）」完成登录')
    }
    setSubmitError('')
    createMutation.mutate({ carrier, trackingNumber: value })
  }

  return (
    <section className={`${PANEL} overflow-hidden`} aria-label="快递查询">
      <div className="flex items-center gap-2 px-4 pt-[15px] pb-1">
        <Truck className="size-3.5 flex-none text-muted-foreground" aria-hidden />
        <b className="text-body font-semibold">快递查询</b>
        <span className="min-w-0 truncate text-meta text-muted-foreground">EMS · 顺丰</span>
      </div>

      <div className="flex flex-col gap-3 px-4 pt-2 pb-4">
        {/* 1. 承运商切换 */}
        <div className="flex items-center gap-2">
          <div className="flex items-center gap-1 rounded-card border border-border bg-secondary/40 p-0.5" role="tablist" aria-label="承运商">
            {CARRIERS.map((c) => {
              const active = c.value === carrier
              return (
                <button
                  key={c.value}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => {
                    setCarrier(c.value)
                    setSubmitError('')
                  }}
                  className={`rounded-ctl px-2.5 py-1 text-small transition-colors ${
                    active
                      ? 'bg-background font-semibold text-foreground shadow-sm'
                      : 'text-muted-foreground hover:text-foreground'
                  }`}
                >
                  {c.label}
                </button>
              )
            })}
          </div>
          <span className="ml-auto flex items-center gap-1.5">
            <StatusBadge tone={sessionTone(currentSession)} size="xs">
              {sessionLabel(currentSession)}
            </StatusBadge>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={loginBusy}
              onClick={() => {
                setSubmitError('')
                loginMutation.mutate(carrier)
              }}
            >
              {loginBusy ? '启动中…' : '扫码登录（远程接管）'}
            </Button>
          </span>
        </div>

        {/* 2. 单号输入 + 查询 */}
        <form
          className="flex flex-wrap items-center gap-2"
          onSubmit={(e) => {
            e.preventDefault()
            onSubmit()
          }}
        >
          <input
            type="text"
            aria-label="运单号"
            value={tracking}
            onChange={(e) => setTracking(e.target.value)}
            placeholder={carrier === 'sf' ? '输入顺丰单号，如 SF1569188465678' : '输入 EMS 单号（13 位数字）'}
            className="h-8 min-w-[180px] flex-1 rounded-card border border-input bg-background px-2.5 text-small text-foreground outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px]"
          />
          <Button type="submit" size="sm" disabled={!tracking.trim() || busy}>
            {busy ? '提交中…' : '查询'}
          </Button>
        </form>

        {submitError ? (
          <p
            role="alert"
            className="rounded-card border border-destructive/25 bg-destructive/5 px-3 py-2 text-small text-destructive"
          >
            {submitError}
          </p>
        ) : null}

        {/* 3. 任务列表 */}
        <div className="flex flex-col gap-1.5">
          <span className="text-meta text-muted-foreground">最近查询</span>
          {tasksQuery.isLoading ? (
            <LoadingBlock size="sm" text="正在加载快递查询任务…" className="justify-start py-1.5" />
          ) : tasksQuery.error ? (
            <ErrorBlock
              error={tasksQuery.error}
              onRetry={() => void tasksQuery.refetch()}
              fallback="加载快递查询任务失败"
              className="px-3 py-2 text-left"
            />
          ) : (tasksQuery.data ?? []).length === 0 ? (
            <p className="text-meta text-muted-foreground">暂无快递查询任务</p>
          ) : (
            <ul className="divide-y divide-border-light overflow-hidden rounded-card border border-border-light">
              {(tasksQuery.data ?? []).map((task) => (
                <TaskRow key={task.id} task={task} />
              ))}
            </ul>
          )}
        </div>
      </div>

      {takeover ? (
        <BrowserTakeoverDialog
          open
          url={takeover.url}
          sessionId={takeover.sessionId}
          onClose={() => {
            setTakeover(null)
            void queryClient.invalidateQueries({ queryKey: ['tools-express-sessions'] })
            void queryClient.invalidateQueries({ queryKey: ['tools-express-tasks'] })
          }}
        />
      ) : null}
    </section>
  )
}
