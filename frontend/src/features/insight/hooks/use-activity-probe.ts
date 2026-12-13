/**
 * 轻量前端焦点探针 Hook（挂在已登录壳层 AppShell）。
 *
 * 采集口径（pet-features.md v3 §4.1）：
 * - 路由切换（nav）与切页/失焦时的停留时长（dwell_ms）；
 * - 是否正在输入态（is_typing，只记布尔位，绝不读输入值或密码框）；
 * - 2s 批量节流上报，最多缓存 50 条，失焦与卸载时立即 flush。
 */

import { useEffect, useRef } from 'react'

import { getOrCreateTabId } from '@/lib/tab-id'

import { reportClientEvents } from '../api'
import { isEditableTarget, parseFrontendRouteContext } from '../domain'
import type { ClientActivityEventInput } from '../types'

const FLUSH_INTERVAL_MS = 2_000
const TYPING_IDLE_MS = 3_000
const MIN_DWELL_MS = 800
const MAX_BUFFER_SIZE = 50

export function useActivityProbe(pathname: string, enabled = true): void {
  const bufferRef = useRef<ClientActivityEventInput[]>([])
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const enteredAtRef = useRef<number>(0)
  const lastPathRef = useRef<string | null>(null)
  const isTypingRef = useRef<boolean>(false)
  const typingTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(() => {
    if (!enabled) return

    const flush = () => {
      if (timerRef.current !== null) {
        clearTimeout(timerRef.current)
        timerRef.current = null
      }
      if (bufferRef.current.length === 0) return
      const batch = bufferRef.current.splice(0, MAX_BUFFER_SIZE)
      void reportClientEvents(batch)
    }

    const enqueue = (event: ClientActivityEventInput) => {
      if (bufferRef.current.length >= MAX_BUFFER_SIZE) {
        bufferRef.current.shift()
      }
      bufferRef.current.push(event)
      if (timerRef.current === null) {
        timerRef.current = setTimeout(flush, FLUSH_INTERVAL_MS)
      }
    }

    const emitDwell = (routePath: string) => {
      const dwellMs = Date.now() - enteredAtRef.current
      if (dwellMs < MIN_DWELL_MS) return
      const ctx = parseFrontendRouteContext(routePath)
      enqueue({
        kind: 'dwell',
        tab_id: getOrCreateTabId(),
        route: routePath,
        action: ctx.action,
        target_type: ctx.targetType,
        target_id: ctx.targetId,
        case_id: ctx.caseId,
        contract_id: ctx.contractId,
        dwell_ms: dwellMs,
        is_typing: isTypingRef.current,
      })
    }

    const prevPath = lastPathRef.current
    if (prevPath !== null && prevPath !== pathname) {
      emitDwell(prevPath)
    }

    lastPathRef.current = pathname
    enteredAtRef.current = Date.now()

    const ctx = parseFrontendRouteContext(pathname)
    enqueue({
      kind: 'nav',
      tab_id: getOrCreateTabId(),
      route: pathname,
      action: ctx.action,
      target_type: ctx.targetType,
      target_id: ctx.targetId,
      case_id: ctx.caseId,
      contract_id: ctx.contractId,
      is_typing: isTypingRef.current,
    })

    const onVisibilityChange = () => {
      if (document.visibilityState === 'hidden') {
        emitDwell(pathname)
        flush()
      } else {
        enteredAtRef.current = Date.now()
      }
    }

    const onInputActivity = (evt: Event) => {
      if (!isEditableTarget(evt.target)) return
      isTypingRef.current = true
      if (typingTimerRef.current !== null) {
        clearTimeout(typingTimerRef.current)
      }
      typingTimerRef.current = setTimeout(() => {
        isTypingRef.current = false
        typingTimerRef.current = null
      }, TYPING_IDLE_MS)
    }

    document.addEventListener('visibilitychange', onVisibilityChange)
    document.addEventListener('keydown', onInputActivity, { passive: true })

    return () => {
      document.removeEventListener('visibilitychange', onVisibilityChange)
      document.removeEventListener('keydown', onInputActivity)
      if (typingTimerRef.current !== null) {
        clearTimeout(typingTimerRef.current)
        typingTimerRef.current = null
      }
      flush()
    }
  }, [pathname, enabled])
}
