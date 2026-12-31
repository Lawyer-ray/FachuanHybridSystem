/**
 * 「打回重写」：把该栏未通过的评审条目拼成重写要求。
 *
 * ## 两条路径（按评审快照是否带 `message_id` 决定）
 *
 * 1. **直接调 regenerate（首选）**：新评审的 `LaneReview.message_id` 是该栏本轮最终
 *    assistant 消息的库主键，前端拿它当 `POST /agent/sessions/{id}/regenerate` 的
 *    `from_message_id`（`agents: [lane]` 只跑该栏），把未通过条目的
 *    `[rubric_id] explanation` 作为 `review_feedback` 发出——服务端把它拼进原提问，
 *    让模型按评审意见重写本栏。
 * 2. **回落到 composer prefill（旧评审）**：历史评审快照没有 `message_id`
 *    （或该消息已不在当前转录里，如翻页/切会话），没有可用的 `from_message_id`，
 *    仍走 `copilot:prefill` 事件通道把重写要求填进草稿，由律师确认后自己点发送。
 *
 * 不新造请求，也不改 Review 快照。
 */

import { useCallback, useEffect, useRef, useState } from 'react'

import { ratableMessageId } from '../../domain'
import type { ReviewView, VerdictView } from '../../domain'
import { COPILOT_PREFILL_EVENT, type CopilotPrefillDetail } from '../../launch'
import { useCopilot } from '../../store'

/** 拼在重写要求最前面的固定引导句（本栏口径，不带别的栏） */
export const REWORK_PREFIX = '上轮评审未通过以下要点，请按这些意见重写本栏回答：'

/** 该栏**未通过**（`met === false`）的条目；判不了（`met === null`）不算未通过 */
export function unmetVerdictsOf(review: ReviewView, lane: string): VerdictView[] {
  return review.verdicts.filter((verdict) => verdict.lane === lane && verdict.met === false)
}

/**
 * 拼发给服务端的 `review_feedback`：只取该栏 `met === false` 的
 * `[rubric_id] explanation` 行（判不了 / 别的栏 / 证据引文都不带）。
 * 该栏没有未通过条目时返回空串（调用方据此不显示按钮）。
 */
export function buildReviewFeedback(review: ReviewView, lane: string): string {
  const unmet = unmetVerdictsOf(review, lane)
  if (unmet.length === 0) return ''
  return unmet
    .map((verdict) => {
      const explanation = verdict.explanation.trim() || '（评审未给出说明）'
      return `[${verdict.rubricId}] ${explanation}`
    })
    .join('\n')
}

/**
 * 拼 composer 预填正文（旧评审降级路径）。与 `review_feedback` 同源，只多一行引导句。
 * 该栏没有未通过条目时返回 `null`（调用方据此不显示按钮）。
 */
export function buildReworkPrompt(review: ReviewView, lane: string): string | null {
  const feedback = buildReviewFeedback(review, lane)
  if (!feedback) return null
  return [REWORK_PREFIX, feedback].join('\n')
}

/** 这次「打回重写」走的是哪条路径 */
export type ReworkMode = 'regenerate' | 'prefill'

export interface ReworkState {
  /** 正在处理的栏（按钮禁用）；`null` = 空闲 */
  busyLane: string | null
  /** 正在处理的栏走哪条路径；`null` = 空闲 */
  busyMode: ReworkMode | null
  /** 最近一次成功的栏；`null` = 无 */
  doneLane: string | null
  /** 最近一次成功的路径；`null` = 无 */
  doneMode: ReworkMode | null
  /** 最近一次失败（栏 + 人读原因）；`null` = 无 */
  error: { lane: string; message: string } | null
  rework: (lane: string) => void
}

/**
 * 派发一次预填事件，靠 getter 观察 detail.text 是否被 Composer 同步读走
 * （与 `launch.dispatchPrefill` 同一判据）：没人读 = 输入框没挂载，不能静默当成功。
 */
function dispatchPrefill(prompt: string): boolean {
  let consumed = false
  const detail: CopilotPrefillDetail = {
    get text() {
      consumed = true
      return prompt
    },
  }
  window.dispatchEvent(new CustomEvent<CopilotPrefillDetail>(COPILOT_PREFILL_EVENT, { detail }))
  return consumed
}

/**
 * 让出一小段时间再派发：同步派发没有可观察的 loading 态，按钮先画出「填入中…」。
 * 延迟仅 0ms，不阻塞任何事。
 */
function nextTick(): Promise<void> {
  return new Promise((resolve) => {
    window.setTimeout(resolve, 0)
  })
}

function errorText(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback
}

export function useRework(review: ReviewView): ReworkState {
  const [busyLane, setBusyLane] = useState<string | null>(null)
  const [busyMode, setBusyMode] = useState<ReworkMode | null>(null)
  const [doneLane, setDoneLane] = useState<string | null>(null)
  const [doneMode, setDoneMode] = useState<ReworkMode | null>(null)
  const [error, setError] = useState<{ lane: string; message: string } | null>(null)
  // 卸载后不再回写状态（0ms 的等待窗口里切走轮次/关面板是可能的）
  const aliveRef = useRef(true)
  useEffect(() => {
    aliveRef.current = true
    return () => {
      aliveRef.current = false
    }
  }, [])

  const rework = useCallback(
    (lane: string) => {
      if (busyLane !== null) return
      const prompt = buildReworkPrompt(review, lane)
      if (prompt === null) {
        setDoneLane(null)
        setDoneMode(null)
        setError({ lane, message: '该栏没有未通过的评审条目，无法生成重写要求' })
        return
      }
      const feedback = buildReviewFeedback(review, lane)

      // 新评审：该栏有 message_id 且这条消息仍在当前转录里（store.regenerate 按它找目标）。
      const laneView = review.lanes.find((item) => item.lane === lane)
      const messageId = laneView?.messageId ?? null
      const state = useCopilot.getState()
      const canRegenerate =
        messageId !== null &&
        state.sessionId !== null &&
        state.messages.some((message) => ratableMessageId(message) === messageId)

      if (canRegenerate) {
        if (state.streaming) {
          setDoneLane(null)
          setDoneMode(null)
          setError({ lane, message: '本轮还在生成中，请等完成后再打回重写' })
          return
        }
        setBusyLane(lane)
        setBusyMode('regenerate')
        setDoneLane(null)
        setDoneMode(null)
        setError(null)
        void (async () => {
          try {
            // 只跑该栏：服务端把 review_feedback 拼进原提问后重写本栏（旧回答标 superseded）。
            await state.regenerate(messageId, 'regenerate', feedback)
            if (!aliveRef.current) return
            // store.regenerate 内部吞异常写 lastError（开流即清空）：非空 = 这次没成
            const failure = useCopilot.getState().lastError
            if (failure) {
              setError({ lane, message: failure })
              return
            }
            setDoneLane(lane)
            setDoneMode('regenerate')
          } catch (regenerateError) {
            if (!aliveRef.current) return
            setError({
              lane,
              message: errorText(regenerateError, '重写本栏失败，请稍后重试'),
            })
          } finally {
            if (aliveRef.current) {
              setBusyLane(null)
              setBusyMode(null)
            }
          }
        })()
        return
      }

      // 旧评审（无 message_id）或目标消息不在当前转录 → 保留 P2-A 的 composer prefill 降级
      setBusyLane(lane)
      setBusyMode('prefill')
      setDoneLane(null)
      setDoneMode(null)
      setError(null)
      void (async () => {
        try {
          await nextTick()
          if (!aliveRef.current) return
          const delivered = dispatchPrefill(prompt)
          if (!delivered) {
            setError({ lane, message: '输入框还没准备好，请确认对话框已打开后重试' })
            return
          }
          setDoneLane(lane)
          setDoneMode('prefill')
        } catch (dispatchError) {
          setError({
            lane,
            message: errorText(dispatchError, '填入输入框失败，请稍后重试'),
          })
        } finally {
          if (aliveRef.current) {
            setBusyLane(null)
            setBusyMode(null)
          }
        }
      })()
    },
    [busyLane, review],
  )

  return { busyLane, busyMode, doneLane, doneMode, error, rework }
}
