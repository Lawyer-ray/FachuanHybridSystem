import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useRef, useState } from 'react'

import { DEFAULT_SYNC_WINDOW_DAYS, INBOX_LIST_KEY, listInbox, listSources, syncAllSources, syncSource } from '../api'
import type { SyncWindowDays } from '../api'
import { INBOX_SYNC_SPEC } from '../constants'
import type { InboxSourceFilter } from '../types'

/**
 * 收件箱同步按钮的状态机。
 *
 * 语义是「同步**当前筛选档位**对应的来源」——idle → syncing → 刷新列表 → idle。
 *
 * ## 为什么必须轮询到完成，而不是 toast 完事
 *
 * 这是**同步**按钮，不是**提交任务**按钮。用户点它的心理预期是「我马上要看到
 * 新邮件」。后端是纯异步的（submit_task 之后立刻返回），若只转 3 秒就提示已提交，
 * 列表不会有任何变化，用户会以为坏了、再点一次，制造重复任务。
 *
 * ## 为什么用 last_sync_at 而不是 last_sync_status 判断完成
 *
 * 后端的 SyncStatus 只有 pending/success/failed，**没有 running**：任务提交后
 * 状态仍是上一次的 success，跑完还是 success，前端无法区分「还没开始」和「已完成」。
 * 因此这里记录点击时刻的 last_sync_at 快照，轮询到它变化即判定完成。
 *
 * ## 为什么有 60 秒上限
 *
 * Playwright 类来源（一张网）后端超时给到 1800s。前端不能无限转圈——用户会以为
 * 卡死。到点停止转圈并提示仍在后台进行，让用户自己决定要不要稍后刷新。
 *
 * ## 为什么卸载要能打断轮询
 *
 * 上面那条 60 秒上限说的是「用户看得见的时候」。用户切走阶段、关掉页面后，
 * 这条轮询链没有任何消费者，却仍会每 2 秒发一次 listSources——最长 60 秒、
 * 30 次请求全是白打的。所以卸载时置位 `cancelledRef`，每个 await 之后早退。
 */

/** 轮询间隔：同步通常是秒级到分钟级，2 秒一次的密度对后端无压力 */
const POLL_INTERVAL_MS = 2_000
/** 轮询上限：超过就停止转圈，按「仍在后台进行」处理 */
const POLL_TIMEOUT_MS = 60_000
/** GET /inbox/messages 单次上限（后端收敛到 1000）；收件箱常态 300+ 条，默认 200 会把前后都截断 */
const INBOX_COUNT_LIMIT = 1000

export type SyncState = 'idle' | 'syncing' | 'background'

export interface SyncResult {
  state: SyncState
  /** 该档位是否可同步（材料包为 false） */
  enabled: boolean
  /** 置灰原因 */
  disabledReason?: string
  /** 本次同步后新增的消息条数；未完成或为 0 时是 null */
  newCount: number | null
  /** 触发同步；档位不可同步时为空操作。days 省略时用默认窗口（3 天） */
  run: (days?: SyncWindowDays) => void
  /** 最近一次同步用的窗口天数，用于在按钮上回显「同步邮箱 · 3天」 */
  lastWindowDays: SyncWindowDays
}

interface SyncableSource {
  id: number
  source_type: string
  is_enabled?: boolean
  poll_interval_minutes?: number
}

/**
 * 与后端 sync-all 同口径：禁用来源与 poll_interval_minutes=0 的来源（材料包 / 客户上传
 * 没有「拉新」动作）不会被提交，目标解析与完成判据都必须跳过它们。字段缺失时按可同步
 * 处理（真实接口恒返回这两个字段，旧投影不因缺字段被误判成不可同步）。
 */
function isSyncableSource(source: SyncableSource): boolean {
  return source.is_enabled !== false && (source.poll_interval_minutes ?? 1) > 0
}

/** 从来源列表里挑出本次要同步的目标 id（「全部」档同样只包含可同步来源） */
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
  const [lastWindowDays, setLastWindowDays] = useState<SyncWindowDays>(DEFAULT_SYNC_WINDOW_DAYS)

  // state 更新是异步的，重复点击要用同步的 ref 拦
  const runningRef = useRef(false)

  // 卸载后整条异步链必须在**下一个 await 后立刻停**：轮询每 2 秒发一次
  // listSources、上限 60 秒，组件已经不在页面上时这些请求既无人消费、
  // 又会在卸载后继续打后端。effect cleanup 置位，各 await 之后早退。
  const cancelledRef = useRef(false)
  useEffect(() => {
    cancelledRef.current = false
    return () => {
      cancelledRef.current = true
    }
  }, [])

  // 先收窄 target：后面闭包里 TS 才能确定它不是 null
  const target = spec.target

  const run = useCallback(
    (days: SyncWindowDays = DEFAULT_SYNC_WINDOW_DAYS) => {
    if (!target || runningRef.current) return
    runningRef.current = true
    setState('syncing')
    setNewCount(null)
    setLastWindowDays(days)

    void (async () => {
      try {
        // 1) 记快照 + 明确本次真正的目标来源（与后端提交口径一致）
        const beforeSources = await listSources()
        if (cancelledRef.current) return
        const targetIds = resolveTargetIds(beforeSources, target)
        if (targetIds.length === 0) {
          // 没有任何可同步来源（含「全部」档只有禁用 / 轮询为 0 的来源）：不进入后台态
          setState('idle')
          return
        }
        const beforeRows = await listInbox({ limit: INBOX_COUNT_LIMIT })
        if (cancelledRef.current) return
        const targetIdSet = new Set(targetIds)
        const baseline = new Map(
          beforeSources.filter((s) => targetIdSet.has(s.id)).map((s) => [s.id, s.last_sync_at]),
        )

        // 2) 提交同步任务
        if (target === 'all') {
          await syncAllSources(days)
          if (cancelledRef.current) return
        } else {
          await Promise.all(targetIds.map((id) => syncSource(id, days)))
          if (cancelledRef.current) return
        }

        // 3) 轮询到**本次目标来源**的 last_sync_at 变化（或超时）
        const startedAt = Date.now()
        for (;;) {
          await new Promise((r) => setTimeout(r, POLL_INTERVAL_MS))
          if (cancelledRef.current) return
          const now = await listSources()
          if (cancelledRef.current) return
          const relevant = now.filter((s) => targetIdSet.has(s.id))
          const allDone = relevant.length > 0 && relevant.every((s) => s.last_sync_at !== baseline.get(s.id))

          if (allDone) break
          if (Date.now() - startedAt >= POLL_TIMEOUT_MS) {
            setState('background')
            return
          }
        }

        // 4) 完成后刷新列表并算出新增条数（按 id 集合差，不依赖两份截断列表的长度）
        const afterRows = await listInbox({ limit: INBOX_COUNT_LIMIT })
        if (cancelledRef.current) return
        await qc.invalidateQueries({ queryKey: INBOX_LIST_KEY })
        if (cancelledRef.current) return
        const beforeIds = new Set(beforeRows.map((row) => row.id))
        const added = afterRows.filter((row) => !beforeIds.has(row.id)).length
        setNewCount(added > 0 ? added : null)
        setState('idle')
      } catch {
        // 请求失败：回到 idle，错误提示由全局错误处理负责
        setState('idle')
      } finally {
        runningRef.current = false
      }
    })()
  }, [qc, target])

  return {
    state,
    enabled: spec.target !== null,
    disabledReason: spec.disabledReason,
    newCount,
    run,
    lastWindowDays,
  }
}
