/**
 * 演示帧 · 自动分段结果表（「产品里没有」的四帧之一）。
 *
 * ## 干什么
 * 把「45 页混装 → 15 类 33 份」的结果一次性摊平：页段 / 类型 / 识别名称 / 置信度，
 * 表尾钉一句「共 N 份 · 页段 1 到 totalPages 无重叠无遗漏」。真产品只给分段动画
 * 与归案后的材料树，评委看不到「整包被切成什么」，这一帧就是补这个视角。
 *
 * ## 边界
 * - **纯展示**：不排序、不合并、不判重叠。行序与页段的合法性由素材包负责，
 *   表尾那句「无重叠无遗漏」是对素材包既有事实的复述，不是这里算出来的结论。
 * - 只吃 `SplitRow[]`：本文件在白名单 import 内（react / lucide / lib / components/shared），
 *   所以行类型就地声明，由调用方把自己的数据映射进来，不反向 import 任何 feature。
 *
 * ## 为什么不那样做
 * - **不给 `filename` 单开一列**：33 行里规范名普遍 30+ 字，第五列会把页段和置信度
 *   挤出同一条视线。规范名降级成「识别名称」下的第二行等宽小字，信息不丢、表不变形。
 * - **不虚拟滚动**：33 行远够不上窗口化的门槛，加虚拟列表反而破坏「一眼看全 45 页
 *   是怎么被切开的」这个演示诉求；`overflow-y-auto` 足够兜住窄屏。
 * - **置信度不做进度条 / 小圆点**：一格数字 + 低于 0.98 转黄，已足以说明
 *   「这 6 份要人看一眼」；多一图形就多一层要讲的解释成本。
 * - **表尾不进滚动区**：表尾是这一帧的结论句，跟着列表滚走就等于没写。
 */

import { cn } from '@/lib/utils'

/** 一行分段结果（与素材包 `PackSegment` 同形，但这是展示侧类型，不互相绑定） */
export interface SplitRow {
  /** 页段，如 `1-5` */
  range: string
  /** 该页段页数 */
  pages: number
  /** 材料类型（15 类之一） */
  type: string
  /** 识别名称 */
  name: string
  /** 规范命名；只在「识别名称」下方作副行显示 */
  filename: string
  /** 置信度 0–1 */
  confidence: number
}

export interface SplitTableProps {
  rows: SplitRow[]
  /** 原件总页数，用于表尾「页段 1 到 N」 */
  totalPages: number
}

/** 低于此值标黄：与业务口径一致（0.98 以下转人工复核） */
const LOW_CONFIDENCE = 0.98

const TH_CLS =
  'sticky top-0 z-10 border-b border-border bg-card px-1.5 py-1.5 text-left text-[10.5px] font-semibold text-muted-foreground'
const TD_CLS = 'px-1.5 py-[5px] text-[11.5px]'

/** 0.973 → `97.3%`：律师看百分比比看小数快 */
function formatConfidence(value: number): string {
  return `${(value * 100).toFixed(1)}%`
}

export function SplitTable({ rows, totalPages }: SplitTableProps) {
  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden rounded-[12px] border border-border bg-card">
      {rows.length === 0 ? (
        <p className="px-3 py-5 text-[11.5px] text-muted-foreground">
          还没有分段结果：材料上传并跑完分段后，这里会按页段列出每一份。
        </p>
      ) : (
        <>
          <div className="min-h-0 flex-1 overflow-y-auto">
            <table className="w-full table-fixed border-collapse text-left">
              <thead>
                <tr>
                  <th scope="col" className={cn(TH_CLS, 'w-[86px]')}>
                    页段
                  </th>
                  <th scope="col" className={cn(TH_CLS, 'w-[92px]')}>
                    类型
                  </th>
                  <th scope="col" className={TH_CLS}>
                    识别名称
                  </th>
                  <th scope="col" className={cn(TH_CLS, 'w-[62px] text-right')}>
                    置信度
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => {
                  const low = row.confidence < LOW_CONFIDENCE
                  return (
                    <tr
                      key={`${row.range}:${row.name}`}
                      className="border-b border-border transition-colors hover:bg-secondary/60"
                    >
                      <td className={cn(TD_CLS, 'whitespace-nowrap font-mono tabular-nums text-foreground')}>
                        {row.range}
                        <span className="ml-1 text-[10.5px] text-muted-foreground">{row.pages} 页</span>
                      </td>
                      <td className={cn(TD_CLS, 'truncate text-muted-foreground')}>{row.type}</td>
                      <td className={TD_CLS}>
                        <div className="truncate text-foreground" title={row.name}>
                          {row.name}
                        </div>
                        <div
                          className="truncate font-mono text-[10.5px] text-muted-foreground"
                          title={row.filename}
                        >
                          {row.filename}
                        </div>
                      </td>
                      <td
                        className={cn(
                          TD_CLS,
                          'text-right font-mono tabular-nums',
                          low ? 'font-semibold text-status-yellow' : 'text-muted-foreground',
                        )}
                      >
                        {formatConfidence(row.confidence)}
                        {low && <span className="sr-only">，需人工确认</span>}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
          <div className="flex-none border-t border-border px-3 py-1.5 text-[10.5px] text-muted-foreground">
            共 {rows.length} 份 · 页段 1 到 {totalPages} 无重叠无遗漏
          </div>
        </>
      )}
    </div>
  )
}
