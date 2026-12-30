import { Copy, Loader2, MessageSquare, Trash2 } from 'lucide-react'
import { Suspense, useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'

import { calendarKeys } from '../../../api'
import { preloadRecognizeDialog, RecognizeDialogLazy } from '@/features/document-recognition'
import { errMessage } from '@/lib/errors'

import { courtSmsDownloadAllUrl, triggerDownload, type CourtSmsDetail } from '../../../api'
import { BTN, BTN_DANGER, BTN_PRIMARY } from '../../../ui'
import { FlowNotice, TaskFlowDialog, type FlowTone } from '../dialog/TaskFlowDialog'
import { StageSteps } from '../dialog/StageSteps'
import { StageStrip } from '../dialog/StageStrip'
import { CaseAssignPicker } from './CaseAssignPicker'
import { copyAllDocFiles } from './copy-files'
import { SMS_STATUS_LABEL, stagesFor } from './stages'
import { SmsSuccessBody } from './SmsSuccessBody'
import { useDateCapture } from './use-date-capture'
import { stageForDisplay } from './stage-display'
import type { UseCourtSmsResult } from './types'

/**
 * 逐段推进的停留时长：第 0 段到第 4 段 = 4 次推进 ⇒ 3.6s。
 *
 * 为什么是 900ms：这五句（解析 → 下载 → 匹配 → 重命名 → 通知）每段一句话，
 * 0.9 秒刚好跟得上；再快只看到一片同时亮起，律师看不出是逐段在推进。
 */
const STAGE_REVEAL_MS = 900

/** jsdom 没有 matchMedia（`undefined`）：裸调用会炸测试，必须走可选链。 */
function prefersReducedMotion(): boolean {
  return typeof window !== 'undefined' && !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
}

/**
 * 展示闸门：`shown` 从第 0 段逐段推进到后端**真实阶段** `target`，到站即停。
 *
 * 为什么需要它：后端可能一开弹窗就回 `completed`（重新打开历史记录），
 * `stageForDisplay` 当帧给出终值，五段一次性全亮——“解析→下载→匹配→重命名→通知”这条
 * 链路一点没显出来。
 *
 * 三条硬性质：
 * 1. 只升到 `target`，绝不越过：不能把还没发生的「发送通知」标成已发生；
 * 2. 弹窗一关就复位到 0，重开时重走一遍；
 * 3. 系统要求减少动效时直接铺满 `target`，不播。
 */
function useStageRamp(target: number, enabled: boolean): number {
  const [reduced] = useState(prefersReducedMotion)
  const [shown, setShown] = useState(() => (prefersReducedMotion() ? target : 0))

  // 目标变动（后端推进 / 换记录 / 关窗）只降不升：往上一律交给下一段定时器，避免跳过中间段
  useEffect(() => {
    if (!enabled) setShown(0)
    else if (reduced) setShown(target)
    else setShown((n) => Math.min(n, target))
  }, [enabled, reduced, target])

  // 一次只排一段：目标推进一段才排下一拍，不一次性铺完
  useEffect(() => {
    if (!enabled || reduced || shown >= target) return
    const id = window.setTimeout(() => setShown((n) => Math.min(n + 1, target)), STAGE_REVEAL_MS)
    return () => window.clearTimeout(id)
  }, [enabled, reduced, shown, target])

  return reduced ? target : shown
}

/** phase/outcome → 弹窗基调 */
function toneOf(flow: UseCourtSmsResult): FlowTone {
  if (flow.phase === 'done') {
    if (flow.outcome === 'completed') return 'success'
    if (flow.outcome === 'manual') return 'manual'
    return 'error'
  }
  if (flow.phase === 'timeout') return 'timeout'
  return 'running'
}

/** 处理中弹窗的错误提示：下载失败等待自动重试 / 爬虫层退避重试中带出的具体报错 */
function runningNotice(detail: CourtSmsDetail | null): { kind: 'warn' | 'error'; text: string } | null {
  if (!detail) return null
  if (detail.status === 'download_failed') {
    return {
      kind: 'warn',
      text: `文书下载失败：${detail.error_message || '未知原因'}。约 1 分钟后自动重试（第 ${Math.min(detail.retry_count + 1, 3)}/3 次），急用可停止并删除后重新提交。`,
    }
  }
  if (detail.status === 'downloading' && detail.download_task_error) {
    return {
      kind: 'warn',
      text: `下载进程出错，正在自动重试：${detail.download_task_error}`,
    }
  }
  return null
}

/** 等待超时弹窗的错误提示：卡住时把已知的报错亮出来，别让用户干等 */
function timeoutNotice(detail: CourtSmsDetail | null): { kind: 'error'; text: string } | null {
  const err = detail?.error_message || detail?.download_task_error
  return err ? { kind: 'error', text: `后台处理异常：${err}` } : null
}

/**
 * 法院短信处理弹窗：提交后打开，动画步进展示「解析→下载→匹配→重命名→通知」；
 * 走到终态给二次操作——成功可逐件/打包下载已重命名文书、查看详情；
 * 匹配不到案件时在线人工分配；失败可一键重试。
 */
export function CourtSmsFlowDialog({
  open,
  onOpenChange,
  flow,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  flow: UseCourtSmsResult
}) {
  const tone = toneOf(flow)
  const detail = flow.detail
  const isMaterial = flow.source === 'material'
  // 客户转交通道没有下载环节，步进器用四步表（下标映射见 stages.ts）
  const stageLabels = stagesFor(flow.source)
  const steps = stageForDisplay(detail, flow.stage, flow.source)
  // 阶段条只在 running / timeout / error / manual 里出现；成功态没有阶段条，不必走动画
  const shownStage = useStageRamp(steps.current, open && tone !== 'success')
  // 失败红标跟着推进走：还没演到的那一段不能先标红（那是提前剧透结论）
  const failedAt = shownStage >= steps.current ? steps.failedAt : null
  const canRetry = flow.smsId !== null && !flow.submitError
  const canAbort = canRetry && (tone === 'running' || tone === 'timeout' || tone === 'error')
  const docs = detail?.documents ?? []
  const [copyAllBusy, setCopyAllBusy] = useState(false)
  const [abortArmed, setAbortArmed] = useState(false)
  const [abortBusy, setAbortBusy] = useState(false)

  // ---- 记一笔旁线（关键日期）----
  // 独立于短信主流程：它失败/超时都不会改变上面的 tone/steps；
  // 弹窗一打开（且短信已处理完）就自动送识别，幂等不重复烧 LLM。
  const capture = useDateCapture()
  const queryClient = useQueryClient()
  const [captureTaskId, setCaptureTaskId] = useState<number | null>(null)
  const captureSmsId = tone === 'success' && detail ? detail.id : null

  useEffect(() => {
    if (!open || captureSmsId == null) return
    preloadRecognizeDialog() // 并行下载确认弹窗 chunk
    void capture.start(captureSmsId)
    // capture 的 start 由 usePollSession 保证重入安全；smsId/open 变化才重跑
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, captureSmsId])

  // 弹窗关闭：停掉轮询（状态保留，重开时对一次账）
  useEffect(() => {
    if (!open) capture.stop()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  useEffect(() => () => capture.reset(), []) // eslint-disable-line react-hooks/exhaustive-deps

  // 两段确认的自动解除定时器：事件处理器里挂的 setTimeout 组件卸载不会自动取消，
  // 不清理就是泄漏（卸载后还回调 setState），存 ref 在关闭/动作完成/卸载时清掉
  const disarmTimer = useRef(0)

  // 弹窗关闭即解除「确认停止」的武装态，下次打开从头确认
  useEffect(() => {
    if (!open) {
      window.clearTimeout(disarmTimer.current)
      setAbortArmed(false)
    }
  }, [open])

  // 卸载兜底清理（定时器 id 是 number，卸载时它可能还挂着）
  useEffect(() => () => window.clearTimeout(disarmTimer.current), [])

  const onAbortClick = async () => {
    if (!abortArmed) {
      setAbortArmed(true)
      window.clearTimeout(disarmTimer.current)
      disarmTimer.current = window.setTimeout(() => setAbortArmed(false), 4000)
      return
    }
    // 进入第二段确认：武装定时器不再需要
    window.clearTimeout(disarmTimer.current)
    setAbortBusy(true)
    try {
      await flow.abortAndRemove()
      toast.success('已停止并删除该短信处理任务')
      onOpenChange(false)
    } catch (e) {
      toast.error(errMessage(e, '停止任务失败，请稍后重试'))
    } finally {
      setAbortBusy(false)
      setAbortArmed(false)
    }
  }

  const copyAll = async () => {
    if (!flow.smsId || docs.length === 0) return
    setCopyAllBusy(true)
    try {
      await copyAllDocFiles(flow.smsId, docs.map((d) => d.name))
    } finally {
      setCopyAllBusy(false)
    }
  }

  // 重试失败（后端拒绝/网络）也要给用户交代，否则按钮恢复原状像什么都没发生
  const onRetryClick = async () => {
    try {
      await flow.retry()
    } catch (e) {
      toast.error(errMessage(e, '重试失败，请稍后重试'))
    }
  }

  // 期限告知类短信会「绑上案件但停在待人工」——那时没有分配案件这回事，
  // 标题不能再说「未匹配到案件」，否则人会被引导去点一个错误的按钮。
  const awaitingManualWithCase = tone === 'manual' && Boolean(detail?.case)
  const headline: Record<FlowTone, string> = {
    running: isMaterial ? '正在处理案件材料…' : '正在处理法院短信…',
    success: '处理完成',
    error: flow.submitError ? (isMaterial ? '材料提交失败' : '短信提交失败') : '处理失败',
    manual: awaitingManualWithCase ? '已归档，需要人工确认' : '未匹配到案件，需要人工分配',
    timeout: '处理时间较长，后台仍在继续',
  }
  const subline: Record<FlowTone, string | undefined> = {
    running: detail
      ? `当前阶段：${SMS_STATUS_LABEL[detail.status] ?? detail.status}`
      : isMaterial
        ? '材料已入库，正在提取案号与当事人'
        : '已提交，正在排队解析',
    success: detail?.case
      ? docs.length > 0
        ? '文书已自动重命名并归档到案件日志'
        : // 没有文书就别说「文书已归档」：这句话曾在一个 0 文书的通知类短信上出现过，
          // 与下方的「本次短信没有附带可下载文书」直接打架
          '短信已归档到案件日志（本次没有可下载文书）'
      : isMaterial
        ? '材料已处理完成'
        : '短信已解析完成',
    error: undefined,
    manual: isMaterial
      ? '材料已解析，但无法确定所属案件——从在办案件中选择一个继续完成归档'
      : awaitingManualWithCase
        ? '短信已归档，但有需要人工处理的事项（见下方说明）'
        : '短信已解析并下载文书，但无法确定所属案件——从在办案件中选择一个继续完成归档',
    timeout: isMaterial
      ? '材料识别可能较慢；可继续等待，或停止并删除任务后重新提交'
      : '法院文书下载可能较慢；可继续等待，或停止并删除任务后重新提交',
  }

  // 客户转交通道的入库明细：被跳过的文件（格式不支持/超大/落盘失败）在弹窗里说清楚，
  // 否则用户以为全部材料都在处理，归档时会发现少了东西。
  const intake = flow.intake
  const intakeNotice =
    intake && (intake.saved.length > 0 || intake.skipped.length > 0) ? (
      <div className="rounded-card border border-border bg-secondary/40 px-3 py-2 text-meta leading-relaxed text-muted-foreground">
        已入库 <span className="font-semibold text-foreground">{intake.saved.length}</span> 件材料
        {intake.skipped.length > 0 && (
          <>
            ，跳过 <span className="font-semibold text-status-yellow-fg">{intake.skipped.length}</span> 件：
            <span className="break-all">
              {intake.skipped.map((s) => `${s.name}（${s.reason}）`).join('；')}
            </span>
          </>
        )}
      </div>
    ) : null

  let body: ReactNode = null
  if (tone === 'running' || tone === 'timeout') {
    const notice = tone === 'running' ? runningNotice(detail) : timeoutNotice(detail)
    body = (
      <div className="flex flex-col gap-2.5">
        <StageSteps steps={stageLabels} current={shownStage} failedAt={failedAt} />
        {intakeNotice}
        {notice && <FlowNotice kind={notice.kind}>{notice.text}</FlowNotice>}
      </div>
    )
  } else if (tone === 'success' && detail) {
    body = (
      <SmsSuccessBody
        detail={detail}
        capture={capture}
        onOpenTask={setCaptureTaskId}
        onRetryCapture={() => void capture.restart(detail.id)}
      />
    )
  } else if (tone === 'error') {
    body = (
      <div className="flex flex-col gap-2.5">
        <StageStrip steps={stageLabels} current={shownStage} failedAt={failedAt} />
        {intakeNotice}
        <FlowNotice kind="error">
          {flow.submitError || detail?.error_message || detail?.download_task_error || '处理失败，可重试或稍后到后台查看'}
        </FlowNotice>
      </div>
    )
  } else if (tone === 'manual' && detail) {
    body = (
      <div className="flex flex-col gap-3">
        {/* 横向紧凑进度条：竖版步进器太占高，会把案件选择区挤到折叠线以下 */}
        <StageStrip steps={stageLabels} current={shownStage} failedAt={failedAt} />
        {intakeNotice}
        {detail.case && detail.error_message ? (
          // 期限告知类：后端把「该取哪份告知书、提前量几天、角色待确认」写在 error_message 里，
          // 这段比案件选择器有用得多，必须原样（保留换行）展示出来
          <div className="whitespace-pre-line rounded-card border border-status-yellow/40 bg-status-yellow-bg px-3 py-2 text-meta leading-relaxed text-foreground">
            {detail.error_message}
          </div>
        ) : null}
        {detail.case_numbers.length > 0 && (
          <div className="rounded-card border border-border bg-secondary/40 px-3 py-2 text-meta leading-relaxed text-muted-foreground">
            短信中解析到案号：<span className="font-semibold text-foreground">{detail.case_numbers.join('、')}</span>
            {detail.party_names.length > 0 && <>（当事人：{detail.party_names.slice(0, 4).join('、')}）</>}
          </div>
        )}
        {!detail.case && (
        <CaseAssignPicker
          busy={flow.actionBusy}
          onAssign={async (caseId) => {
            // 失败时 CaseAssignPicker 维持原状可重试；成功后基调切回 running 继续跟进
            try {
              await flow.assignCase(caseId)
            } catch (e) {
              toast.error(errMessage(e, '指定案件失败，请重试'))
            }
          }}
        />
        )}
        {/* 不再放提示条：subline 已说明「指定后自动归档并发送通知」，省下的高度给候选列表 */}
      </div>
    )
  }

  return (
    <TaskFlowDialog
      open={open}
      onOpenChange={onOpenChange}
      icon={<MessageSquare className="h-5 w-5" />}
      title={isMaterial ? '客户材料归档' : '收法院短信'}
      tone={tone}
      headline={headline[tone]}
      subline={subline[tone]}
      wide={tone === 'success' || tone === 'manual'}
      footer={
        <>
          {tone === 'success' && docs.length > 0 && flow.smsId !== null && (
            <button type="button" className={BTN + ' mr-auto'} disabled={copyAllBusy} onClick={() => void copyAll()}>
              {copyAllBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Copy className="h-3.5 w-3.5" />}
              全部复制
            </button>
          )}
          {tone === 'success' && docs.length > 1 && flow.smsId !== null && (
            <button type="button" className={BTN_PRIMARY} onClick={() => void triggerDownload(() => courtSmsDownloadAllUrl(flow.smsId!))}>
              打包下载 {docs.length} 件
            </button>
          )}
          {tone === 'timeout' && (
            <button type="button" className={BTN} onClick={flow.resume}>
              继续等待
            </button>
          )}
          {(tone === 'error' || tone === 'manual') && canRetry && (
            <button type="button" className={BTN} disabled={flow.actionBusy} onClick={() => void onRetryClick()}>
              {tone === 'manual' ? '重新自动匹配' : '重试处理'}
            </button>
          )}
          {canAbort && (
            <button
              type="button"
              className={BTN_DANGER + ' mr-auto'}
              disabled={flow.actionBusy || abortBusy}
              onClick={() => void onAbortClick()}
            >
              {abortBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Trash2 className="h-3.5 w-3.5" />}
              {abortArmed ? '确认停止并删除？' : '停止并删除'}
            </button>
          )}
          <button type="button" className={tone === 'success' || tone === 'timeout' ? BTN : BTN_PRIMARY} onClick={() => onOpenChange(false)}>
            关闭
          </button>
        </>
      }
    >
      {body}

      {/* 日期确认弹窗（懒加载）：接管旁线已建好的识别任务，不重传文件；
          案件已由短信绑定，弹窗内不出案件选择器。写入成功后刷新日历。 */}
      {captureTaskId != null && (
        <Suspense fallback={null}>
          <RecognizeDialogLazy
            open
            taskId={captureTaskId}
            file={null}
            onClose={() => setCaptureTaskId(null)}
            onSaved={() => {
              void queryClient.invalidateQueries({ queryKey: calendarKeys.all })
              if (captureSmsId != null) void capture.refresh(captureSmsId)
            }}
          />
        </Suspense>
      )}
    </TaskFlowDialog>
  )
}
