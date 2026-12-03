import { useMemo } from 'react'

import type { ArchiveChecklist, ArchiveChecklistItem } from '../../../api'

/** 没有扫描归位时的常量化空数组：函数返回值要稳，别每次渲染造一个新的 */
const EMPTY_DOCS: readonly string[] = []

/**
 * 扫描归位叠加到清单上的那一层「显示完成度」。
 *
 * ## 为什么要一层
 *
 * 回放演的是「12 页纸一次进，机器自己认类别、自己归位」。识别结果必须长在**清单**上
 * （材料出现、行变绿、n/m 上涨），而不是在面板里刷日志——那是 2026-12-03 用户实指的要求。
 * 但那是**服务端数据**，演出不能写库（关掉工作台就该消失），所以叠一层只读显示态。
 *
 * ## 三条约束
 *
 * 1. **按 code 不按展示序号**：精简视图会把未完成的非模板项滤掉，序号会漂；
 * 2. **只算非模板项**：与后端 `completed_count` / `total_count` 同一口径，
 *    否则模板项永远「已完成」会把进度算爆；
 * 3. **不碰 `canArchive`**：缺口与「确认归档」只认服务端数据——演出可以演「补齐了」，
 *    但不能解锁一个不可逆动作（见 `ArchiveChecklistPanel`）。
 */
export function useScanOverlay(
  data: ArchiveChecklist | undefined,
  scanFiledByItemNo: ReadonlyMap<number, readonly string[]> | null,
): {
  scanDocsOf: (item: ArchiveChecklistItem) => readonly string[]
  isDone: (item: ArchiveChecklistItem) => boolean
  doneCount: number
  totalCount: number
  donePercent: number
  requiredDoneCount: number
} {
  const scanByCode = useMemo(() => {
    if (!scanFiledByItemNo || !data) return null
    const byCode = new Map<string, readonly string[]>()
    for (const [itemNo, docs] of scanFiledByItemNo) {
      const target = data.items[itemNo - 1]
      if (target) byCode.set(target.code, docs)
    }
    return byCode
  }, [scanFiledByItemNo, data])

  return useMemo(() => {
    const scanDocsOf = (item: ArchiveChecklistItem) => scanByCode?.get(item.code) ?? EMPTY_DOCS
    const isDone = (item: ArchiveChecklistItem) => item.completed || scanDocsOf(item).length > 0
    // 演出多出来的完成项（只算非模板，与后端 completed_count 同口径）
    const extraDone = scanByCode
      ? (data?.items ?? []).filter((i) => i.template == null && !i.completed && scanDocsOf(i).length > 0)
      : []
    const totalCount = data?.total_count ?? 0
    const doneCount = (data?.completed_count ?? 0) + extraDone.length
    return {
      scanDocsOf,
      isDone,
      doneCount,
      totalCount,
      donePercent: totalCount > 0 ? Math.min(100, (doneCount / totalCount) * 100) : 0,
      requiredDoneCount: (data?.required_completed_count ?? 0) + extraDone.filter((i) => i.required).length,
    }
  }, [data, scanByCode])
}
