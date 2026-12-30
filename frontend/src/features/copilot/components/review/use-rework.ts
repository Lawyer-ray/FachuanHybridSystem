/**
 * 「打回重写」：把该栏未通过的评审条目拼成重写要求，填进输入框。
 *
 * ## 为什么填 composer 而不是调 regenerate
 *
 * 1. 评审视图里没有栏对应的 message id（`LaneView` / `ReviewView` 都没有），
 *    `POST /agent/sessions/{id}/regenerate` 的 `from_message_id` 是必填的库主键；
 * 2. 即使拿得到 id，`RegenerateIn` 只有 `from_message_id` / `mode` / `agents`，
 *    服务端复用**原提问**重跑，没有任何字段能承载「评审意见」这段文字——本批后端
 *    零改动，调 regenerate 只会把原问题原样再答一遍，等于没按评审重写。
 *
 * 所以降级为：拼好重写要求 → 走 Composer 已有的 `copilot:prefill` 事件通道追加到
 * 草稿，律师确认后自己点发送。不新造请求，也不改 Review 快照（影子模式口径不变）。
 */

import { useCallback, useEffect, useRef, useState } from 'react'

import type { ReviewView, VerdictView } from '../../domain'
import { COPILOT_PREFILL_EVENT, type CopilotPrefillDetail } from '../../launch'

/** 拼在重写要求最前面的固定引导句（本栏口径，不带别的栏） */
export const REWORK_PREFIX = '上轮评审未通过以下要点，请按这些意见重写本栏回答：'

/** 该栏**未通过**（`met === false`）的条目；判不了（`met === null`）不算未通过 */
export function unmetVerdictsOf(review: ReviewView, lane: string): VerdictView[] {
  return review.verdicts.filter((verdict) => verdict.lane === lane && verdict.met === false)
}

/**
 * 拼「重写要求」正文。只取该栏 `met === false` 的 `[rubric_id] explanation`；
 * 判不了的（`unscoredReason` 非空 / `met === null`）跳过，不带证据引文与别栏内容。
 * 该栏没有未通过条目时返回 `null`（调用方据此不显示按钮）。
 */
export function buildReworkPrompt(review: ReviewView, lane: string): string | null {
  const unmet = unmetVerdictsOf(review, lane)
  if (unmet.length === 0) return null
  const lines = unmet.map((verdict) => {
    const explanation = verdict.explanation.trim() || '（评审未给出说明）'
    return `[${verdict.rubricId}] ${explanation}`
  })
  return [REWORK_PREFIX, ...lines].join('\n')
}

export interface ReworkState {
  /** 正在处理的栏（按钮禁用、显示「填入中…」）；`null` = 空闲 */
  busyLane: string | null
  /** 最近一次成功填入的栏；`null` = 无 */
  doneLane: string | null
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

export function useRework(review: ReviewView): ReworkState {
  const [busyLane, setBusyLane] = useState<string | null>(null)
  const [doneLane, setDoneLane] = useState<string | null>(null)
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
        setError({ lane, message: '该栏没有未通过的评审条目，无法生成重写要求' })
        return
      }
      setBusyLane(lane)
      setDoneLane(null)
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
        } catch (dispatchError) {
          setError({
            lane,
            message: dispatchError instanceof Error ? dispatchError.message : '填入输入框失败，请稍后重试',
          })
        } finally {
          if (aliveRef.current) setBusyLane(null)
        }
      })()
    },
    [busyLane, review],
  )

  return { busyLane, doneLane, error, rework }
}
