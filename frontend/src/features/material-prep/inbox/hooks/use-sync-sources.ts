import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useRef, useState } from 'react'

import {
  DEFAULT_SYNC_WINDOW_DAYS,
  INBOX_COUNTS_KEY,
  INBOX_SOURCES_KEY,
  listSources,
  syncAllSources,
  syncSource,
} from '../api'
import type { SyncWindowDays } from '../api'
import { INBOX_SYNC_SPEC } from '../constants'
import type { InboxSourceFilter } from '../types'
import { refreshInboxList } from './refresh-inbox-list'

/**
 * 收件箱同步按钮的状态机（瘦身版：零多余全量拉取 + 支持 running/failed 态透出）。
 *
 * 相比旧实现的三处改进：
 * 1. 不再在同步前后各拉一次 `listInbox({ limit: 1000 })` 算差值——直接读取后端返回的
 *    `last_sync_new_count`，结束后只做一次 `invalidateQueries(INBOX_LIST_KEY)`；
 * 2. 识别后端 `last_sync_status === 'running'`，避免在任务仍在执行时提前误判完成；
 * 3. 若任一目标来源以 `failed` 收尾，把 `last_sync_error` 透出到 `syncError`，
 *    不再静默回到 `idle`。
 */

/** 轮询间隔：同步通常是秒级到分钟级，2 秒一次的密度对后端无压力 */
const POLL_INTERVAL_MS = 2_000
/** 轮询上限：超过就停止转圈，按「仍在后台进行」处理 */
const POLL_TIMEOUT_MS = 60_000

export type SyncState = 'idle' | 'syncing' | 'background'

export interface SyncResult {
  state: SyncState
  /** 该档位是否可同步（短信为 false） */
  enabled: boolean
  /** 置灰原因 */
  disabledReason?: string
  /** 本次同步后新增的消息条数；未完成或为 0 时是 null */
  newCount: number | null
  /** 最近一次同步的失败原因（成功或未完成时为 null） */
  syncError?: string | null
  /** 触发同步；档位不可同步时为空操作。days 省略时用默认窗口（3 天） */
  run: (days?: SyncWindowDays) => void
  /** 最近一次同步用的窗口天数，用于在按钮上回显 */
  lastWindowDays: SyncWindowDays
}

interface SyncableSource {
  id: number
  display_name?: string
  source_type: string
  is_enabled?: boolean
  poll_interval_minutes?: number
  last_sync_at?: string | null
  last_sync_status?: string
  last_sync_error?: string
  last_sync_new_count?: number
}

function isSyncableSource(source: SyncableSource): boolean {
  return source.is_enabled !== false && (source.poll_interval_minutes ?? 1) > 0
}

function resolveTargetIds(
  sources: SyncableSource[],
  target: readonly string[] | 'all',
): number[] {
  const syncable = sources.filter(isSyncableSource)
  if (target === 'all') return syncable.map((s) => s.id)
  const wanted = new Set(target)
  return syncable.filter((s) => wanted.has(s.source_type)).map((s) => s.id)
}

export function useSyncSources(source: InboxSourceFilter): SyncResult {
  const qc = useQueryClient()
  const spec = INBOX_SYNC_SPEC[source]

  const [state, setState] = useState<SyncState>('idle')
  const [newCount, setNewCount] = useState<number | null>(null)
  const [syncError, setSyncError] = useState<string | null>(null)
  const [lastWindowDays, setLastWindowDays] = useState<SyncWindowDays>(DEFAULT_SYNC_WINDOW_DAYS)

  const runningRef = useRef(false)
  const cancelledRef = useRef(false)
  useEffect(() => {
    cancelledRef.current = false
    return () => {
      cancelledRef.current = true
    }
  }, [])

  const target = spec.target

  const run = useCallback(
    (days: SyncWindowDays = DEFAULT_SYNC_WINDOW_DAYS) => {
      if (!target || runningRef.current) return
      runningRef.current = true
      setState('syncing')
      setNewCount(null)
      setSyncError(null)
      setLastWindowDays(days)

      void (async () => {
        try {
          // 1) 记录来源基线快照（无需拉全量消息列表）
          const beforeSources = (await listSources()) as SyncableSource[]
          if (cancelledRef.current) return
          const targetIds = resolveTargetIds(beforeSources, target)
          if (targetIds.length === 0) {
            setState('idle')
            return
          }
          const targetIdSet = new Set(targetIds)
          const baseline = new Map(
            beforeSources.filter((s) => targetIdSet.has(s.id)).map((s) => [s.id, s.last_sync_at]),
          )

          // 2) 提交快车道同步任务
          if (target === 'all') {
            await syncAllSources(days)
            if (cancelledRef.current) return
          } else {
            await Promise.all(targetIds.map((id) => syncSource(id, days)))
            if (cancelledRef.current) return
          }

          // 3) 轮询到全部目标来源完成（last_sync_at 变化且不再为 running）
          const startedAt = Date.now()
          let completedSources: SyncableSource[] = []
          for (;;) {
            await new Promise((r) => setTimeout(r, POLL_INTERVAL_MS))
            if (cancelledRef.current) return
            const now = (await listSources()) as SyncableSource[]
            if (cancelledRef.current) return
            const relevant = now.filter((s) => targetIdSet.has(s.id))
            const allDone =
              relevant.length > 0 &&
              relevant.every(
                (s) => s.last_sync_status !== 'running' && s.last_sync_at !== baseline.get(s.id),
              )

            if (allDone) {
              completedSources = relevant
              break
            }
            if (Date.now() - startedAt >= POLL_TIMEOUT_MS) {
              setState('background')
              return
            }
          }

          // 4) 仅失效查询一次，从来源结果直接读取新增条数与错误信息
          await Promise.all([
            refreshInboxList(qc),
            qc.invalidateQueries({ queryKey: INBOX_COUNTS_KEY }),
            qc.invalidateQueries({ queryKey: INBOX_SOURCES_KEY }),
            qc.invalidateQueries({ queryKey: ['home-inbox'] }),
          ])
          if (cancelledRef.current) return

          const added = completedSources.reduce((sum, s) => sum + Math.max(0, s.last_sync_new_count ?? 0), 0)
          const failed = completedSources.find((s) => s.last_sync_status === 'failed')
          if (failed) {
            const label = failed.display_name ? `${failed.display_name}：` : ''
            setSyncError(`${label}${failed.last_sync_error || '同步失败，请检查邮箱连接设置'}`)
          }
          setNewCount(added > 0 ? added : null)
          setState('idle')
        } catch {
          setState('idle')
        } finally {
          runningRef.current = false
        }
      })()
    },
    [qc, target],
  )

  return {
    state,
    enabled: spec.target !== null,
    disabledReason: spec.disabledReason,
    newCount,
    syncError,
    run,
    lastWindowDays,
  }
}
