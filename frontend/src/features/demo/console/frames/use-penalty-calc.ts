/**
 * 违约金分段：数据获取 + 兜底（与 `PenaltyCalcTable` 分开放，避免一个文件同时导出
 * 组件与 hook 触发 react-refresh/only-export-components）。
 *
 * 口径与后端 `run/calc_table` 一致：合同第七条日万分之五、**半开区间**（算到截止日前一天）、
 * 5 段独立基数。写成闭区间每段多一天，合计变 27,216.03——差一天就会在台上被问到。
 */

import { useEffect, useState } from 'react'

import { fetchDemoCalcTable, type DemoCalcRow, type DemoCalcTableData, type DemoCalcTotals } from '../demo-api'

/** 后端不可达时的兜底分段表（与真引擎同口径：合同第七条日万分之五、半开区间）。 */
const FALLBACK_ROWS: DemoCalcRow[] = [
  { batch: '第1批', principal: '98200.00', start: '2026-05-16', end: '2026-06-28', days: 43, daily: '49.10', interest: '2111.30' },
  { batch: '第1批', principal: '68200.00', start: '2026-06-28', end: '2026-11-20', days: 145, daily: '34.10', interest: '4944.50' },
  { batch: '第2批', principal: '128118.00', start: '2026-06-16', end: '2026-08-31', days: 76, daily: '64.06', interest: '4868.48' },
  { batch: '第2批', principal: '120118.00', start: '2026-08-31', end: '2026-11-20', days: 81, daily: '60.06', interest: '4864.78' },
  { batch: '第3批', principal: '159682.00', start: '2026-07-16', end: '2026-11-20', days: 127, daily: '79.84', interest: '10139.81' },
]

const FALLBACK_TOTALS: DemoCalcTotals = {
  principal: '348000.00',
  penalty: '26928.87',
  claim: '374928.87',
  segments: 5,
  rule: '合同第七条：逾期部分日万分之五；本金一变动就切段',
  basis: '兜底值（后端未响应）',
}

export interface PenaltyCalc {
  rows: DemoCalcRow[]
  totals: DemoCalcTotals
  /** true = 来自引擎；false = 兜底静态表 */
  live: boolean
}

/** 取一次分段表（失败回落兜底）。提成 hook 是因为摘要那几行也要用同一个合计。 */
export function usePenaltyCalc(): PenaltyCalc {
  const [data, setData] = useState<DemoCalcTableData | null>(null)
  useEffect(() => {
    let alive = true
    void fetchDemoCalcTable().then((res) => {
      if (alive && res) setData(res)
    })
    return () => {
      alive = false
    }
  }, [])
  return data ? { rows: data.rows, totals: data.totals, live: true } : { rows: FALLBACK_ROWS, totals: FALLBACK_TOTALS, live: false }
}
