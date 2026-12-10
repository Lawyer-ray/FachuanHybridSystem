import { useEffect, useState } from 'react'

import { friendlyTime } from '@/lib/format'
import { getPdfSplitJob } from '../../api'
import { engineLabel } from '../../draft'
import type { CloudEngine } from '../../types'

/**
 * 「这批段是哪次识别出来的、用了哪几个引擎、成没成」——顶栏那行小字的数据源。
 *
 * 为什么按 jobId 现查而不是记在草稿里：`splitRef` 只存任务号，识别当时的引擎选择
 * 与结束状态都在后端任务上。抄进草稿就是第二份会漂的真相（重跑一次任务，草稿不会
 * 跟着更新），而律师问的恰恰是「上次到底怎么跑的」。
 *
 * 为什么失败一律返回 null：这只是**附加信息**。顶栏靠它显示一行小字，查不到最多
 * 少一行，绝不能让阅读器报错——与 findReusable / inflight 两个查询端点同一条纪律。
 */

/** 任务详情里本行要用的字段（进度 / 下载那些留给轮询与下载条，不在这里收） */
export interface RunInfo {
  status: string
  totalPages: number
  layoutMode: string
  cloudBackend: string
  /** 逗号分隔的全部参与引擎（后端 `dual_engines`，含正主）；空串 = 没开交叉比对 */
  dualEngines: string
  startedAt?: string
  finishedAt?: string
  errorMessage?: string
}

type PdfSplitJobPayload = Awaited<ReturnType<typeof getPdfSplitJob>>

export function readRunInfo(payload: PdfSplitJobPayload): RunInfo {
  return {
    status: payload.status,
    totalPages: Number.isFinite(payload.total_pages) ? payload.total_pages : 0,
    // 两个枚举字段后端都有默认值；缺省时按默认值收，别把空串当「没选引擎」显示
    layoutMode: payload.layout_mode || 'fast_text',
    cloudBackend: payload.cloud_backend || 'auto',
    dualEngines: payload.dual_engines || '',
    startedAt: payload.started_at || undefined,
    finishedAt: payload.finished_at || undefined,
    // 后端失败时该字段是空串（schema 默认），不是「有错误信息」——空串一律收成 undefined
    errorMessage: payload.error_message || undefined,
  }
}

/** GET /pdf-splitting/jobs/{job_id} 的容错版：任何失败都当作「没有这条信息」 */
export async function fetchRunInfo(jobId: string): Promise<RunInfo | null> {
  try {
    return readRunInfo(await getPdfSplitJob(jobId))
  } catch {
    // 见文件头：查失败只是少一行附加信息，不能把阅读器拖进错误态
    return null
  }
}

/**
 * 给定任务号拉一次任务详情。`jobId` 为空（人工拆分 / 旧草稿没有 splitRef）时
 * 一个请求都不发，直接返回 null——顶栏那行的判据就是「有没有任务号」。
 */
export function useRunInfo(jobId: string | null | undefined): RunInfo | null {
  const [info, setInfo] = useState<RunInfo | null>(null)

  useEffect(() => {
    if (!jobId) {
      setInfo(null)
      return
    }
    let cancelled = false
    // 换任务先清掉上一条：顶着上一份任务的引擎和状态显示，比什么都不显示更糟
    setInfo(null)
    void fetchRunInfo(jobId).then((next) => {
      if (!cancelled) setInfo(next)
    })
    return () => {
      cancelled = true
    }
  }, [jobId])

  return info
}

/** 后端 status → 中文。将来新增状态时原样显示，不丢信息 */
const STATUS_LABELS: Record<string, string> = {
  pending: '待处理',
  processing: '处理中',
  review_required: '待复核',
  exporting: '导出中',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消',
}

export function runStatusLabel(status: string): string {
  return STATUS_LABELS[status] || status || '状态未知'
}

/**
 * 引擎列怎么读：`dual_engines` 有值时它已包含正主（后端 create 的口径），直接用它，
 * 否则只看 `cloud_backend`。`auto` 是「没锁平台、让后端容灾」，翻成「自动容灾」——
 * 把内部枚举值原样吐给律师等于没说。
 */
export function runEnginesLabel(info: RunInfo): string {
  const engines = info.dualEngines
    .split(',')
    .map((code) => code.trim())
    .filter(Boolean)
  if (engines.length > 0) {
    // 后端将来加引擎时 engineLabel 会把未知码原样回显（见 draft/engine.ts）
    return engines.map((code) => engineLabel(code as CloudEngine)).join(' + ')
  }
  if (!info.cloudBackend || info.cloudBackend === 'auto') return '自动容灾'
  return engineLabel(info.cloudBackend as CloudEngine)
}

/** 失败原因只给前 40 字：顶栏只有一行，完整信息在任务详情里 */
function firstChars(text: string, max: number): string {
  const chars = Array.from(text.trim())
  return chars.length > max ? `${chars.slice(0, max).join('')}…` : chars.join('')
}

/** 顶栏那行小字：`<时间> · <引擎> · <状态>`；失败时在状态后补原因前 40 字 */
export function runLine(info: RunInfo): string {
  const at = info.startedAt ?? info.finishedAt
  // 没开始 / 解析失败时给「时间未知」，不吐一个空的时间段（「识别： · …」）
  const time = (at && friendlyTime(at)) || '时间未知'
  const reason = info.status === 'failed' && info.errorMessage ? `：${firstChars(info.errorMessage, 40)}` : ''
  return `${time} · ${runEnginesLabel(info)} · ${runStatusLabel(info.status)}${reason}`
}
