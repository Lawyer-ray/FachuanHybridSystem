import { useCallback, useEffect, useRef, useState } from 'react'
import { toast } from 'sonner'

import { errMessage } from '@/lib/errors'

import {
  getCourtSmsCollectCapability,
  getCourtSmsCollectStatus,
  startCourtSmsCollect,
  type CourtSmsCollectCapability,
  type CourtSmsCollectImported,
} from '../../../api'

/** 轮询节奏：1.5s（后端在跑登录/下载，比处理弹窗的 2s 略密一点，体感更跟手） */
const POLL_MS = 1500
/** 轮询上限：6 分钟（浏览器模式后端最长等 5 分钟验证码，再留 1 分钟收尾） */
const MAX_POLLS = 240
/** 排队超过这么多拍（45s）说明后台队列没在跑：白等下去只会让律师以为在收 */
const QUEUE_HINT_AFTER_POLLS = 30

/** 卡片上的四态：空闲 / 正在排队 / 后台在跑 / 结束（成功失败看 message） */
export type CollectPhase = 'idle' | 'starting' | 'running' | 'done' | 'failed'

export interface SmsCollectState {
  phase: CollectPhase
  /** 这台机型怎么收（进卡片时探测一次；null = 还在探） */
  capability: CourtSmsCollectCapability | null
  /** 后端阶段：queued / logging_in / collecting / done / failed */
  status: string
  imported: CourtSmsCollectImported[]
  skipped: string[]
  failed: string[]
  /** 一句话结果或失败原因（直接显示给律师，不加工） */
  message: string
}

export interface UseSmsCollectResult extends SmsCollectState {
  /** 有送达收进来时回调（卡片据此打开处理弹窗） */
  start: (content: string, digits: string) => Promise<void>
  reset: () => void
}

const INITIAL: SmsCollectState = {
  phase: 'idle',
  capability: null,
  status: '',
  imported: [],
  skipped: [],
  failed: [],
  message: '',
}

/**
 * 「填手机号收短信」编排：排队 → 轮询状态 → 有结果就回调打开处理弹窗。
 *
 * 为什么不塞进 `useCourtSms`：那是「已有一条短信」的状态机（提交/轮询详情/人工分配），
 * 而这里是「连短信都还没有」的取数流程，两者生命周期和轮询对象都不同；
 * 合在一起会让那个已经很长的 hook 再多一条互斥状态轴。
 */
export function useCourtSmsCollect({
  onImported,
}: {
  onImported: (smsId: number) => void
}): UseSmsCollectResult {
  const [state, setState] = useState<SmsCollectState>(INITIAL)
  const cancelled = useRef(false)
  const pollSession = useRef(0)
  const timer = useRef(0)

  useEffect(() => {
    cancelled.current = false
    return () => {
      cancelled.current = true
      window.clearTimeout(timer.current)
    }
  }, [])

  // 能力探测只在进卡片时探一次：它由「这台机器有没有 plugins 子模块」决定，不会中途变
  useEffect(() => {
    let alive = true
    getCourtSmsCollectCapability()
      .then((capability) => {
        if (alive) setState((s) => ({ ...s, capability }))
      })
      .catch(() => {
        // 探测失败不挡收短信：后端真跑的时候还会再判一次，这里静默按「未知」处理
        if (alive) setState((s) => ({ ...s, capability: null }))
      })
    return () => {
      alive = false
    }
  }, [])

  const sleep = (ms: number) =>
    new Promise<void>((resolve) => {
      timer.current = window.setTimeout(resolve, ms)
    })

  const start = useCallback(
    async (content: string, digits: string) => {
      const session = ++pollSession.current
      const isStale = () => cancelled.current || session !== pollSession.current
      setState((s) => ({ ...s, phase: 'starting', status: '', imported: [], skipped: [], failed: [], message: '' }))

      let jobId: string
      try {
        jobId = (await startCourtSmsCollect(content, digits)).jobId
      } catch (e) {
        if (isStale()) return
        const message = errMessage(e, '收短信任务没排上，请稍后重试')
        setState((s) => ({ ...s, phase: 'failed', message }))
        toast.error(message)
        return
      }
      if (isStale()) return
      setState((s) => ({ ...s, phase: 'running', status: 'queued' }))

      for (let i = 0; i < MAX_POLLS; i++) {
        await sleep(POLL_MS)
        if (isStale()) return
        try {
          const status = await getCourtSmsCollectStatus(jobId)
          if (isStale()) return
          if (status.status === 'done') {
            // 生成物里 default_factory 的字段是可选的（后端一定给），这里补成必有
            const imported = status.imported ?? []
            setState((s) => ({
              ...s,
              phase: 'done',
              status: status.status,
              imported,
              skipped: status.skipped ?? [],
              failed: status.failed ?? [],
              message: status.message || '',
            }))
            const first = imported[0]
            if (first) {
              toast.success(status.message || `收到 ${imported.length} 条法院送达`)
              onImported(first.sms_id)
            } else {
              toast.info(status.message || '没有新的送达')
            }
            return
          }
          if (status.status === 'failed') {
            setState((s) => ({
              ...s,
              phase: 'failed',
              status: status.status,
              skipped: status.skipped ?? [],
              failed: status.failed ?? [],
              message: status.message || '',
            }))
            toast.error(status.message || '收短信失败')
            return
          }
          // 排队迟迟不动 = qcluster 没起（本机常见：只开了 runserver）。别让律师干等 6 分钟。
          const stuckQueued = status.status === 'queued' && i >= QUEUE_HINT_AFTER_POLLS
          setState((s) => ({
            ...s,
            status: status.status,
            message: stuckQueued ? '后台任务队列没在运行（qcluster），先 make q 再试' : status.message || '',
          }))
        } catch (e) {
          if (isStale()) return
          // 任务过期（404）或网络抖动：继续轮询到上限，超时由下面的兜底收尾
          setState((s) => ({ ...s, message: errMessage(e, '状态查询失败，继续重试…') }))
        }
      }
      if (isStale()) return
      setState((s) => ({ ...s, phase: 'failed', message: '等太久了还没结果，稍后到「历史」里看看' }))
    },
    [onImported],
  )

  const reset = useCallback(() => {
    pollSession.current += 1
    window.clearTimeout(timer.current)
    setState((s) => ({ ...INITIAL, capability: s.capability }))
  }, [])

  return { ...state, start, reset }
}
