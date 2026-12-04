/**
 * 变更历史的行渲染：字段级 diff（红删绿增）。
 *
 * 从 `PartyRelationsTabs` 拆出来是为了让它当「tab 壳」——本文件只回答「一条改动长什么样」，
 * 取数、三态、分页提示留在壳里，两边互不牵动。
 */

import { FIELD_LABEL } from '../../domain'
import type { PartyHistoryItem } from '../../types'

const ACTION_LABEL: Record<PartyHistoryItem['action'], string> = {
  created: '建档',
  updated: '更新',
  merged: '合并',
}

export function HistoryList({ items, total }: { items: PartyHistoryItem[]; total: number }) {
  return (
    <>
      <ul className="divide-y divide-border-light">
        {items.map((item, index) => (
          <li key={`${item.at}-${item.field ?? item.action}-${index}`} className="px-4 py-2.5">
            <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
              <span className="text-[11.5px] text-muted-foreground tabular-nums">
                {formatWhen(item.at)}
              </span>
              <span className="text-[11.5px] text-muted-foreground">{item.user || '系统'}</span>
              <span className="text-[12.5px] font-[550] text-foreground">{fieldName(item)}</span>
            </div>
            {item.old_value == null && item.new_value == null ? null : (
              <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[12px]">
                {item.old_value == null ? null : (
                  <del className="rounded-[4px] bg-status-red-bg px-1 py-[1px] text-status-red line-through decoration-status-red/50">
                    {item.old_value || '（空）'}
                  </del>
                )}
                {item.old_value == null || item.new_value == null ? null : (
                  <span className="text-muted-foreground">→</span>
                )}
                {item.new_value == null ? null : (
                  <ins className="rounded-[4px] bg-status-green-bg px-1 py-[1px] text-status-green no-underline">
                    {item.new_value || '（空）'}
                  </ins>
                )}
              </div>
            )}
          </li>
        ))}
      </ul>
      {total > items.length ? (
        <p className="border-t border-border-light px-4 py-2 text-[11px] text-muted-foreground">
          仅显示最近 {items.length} 条，共 {total} 条
        </p>
      ) : null}
    </>
  )
}

/** 字段中文名：优先查 `FIELD_LABEL`（与列表/提示共用同一份），后端 label 兜底 */
function fieldName(item: PartyHistoryItem): string {
  if (item.field) return FIELD_LABEL[item.field] ?? item.field_label ?? item.field
  return ACTION_LABEL[item.action]
}

/** 到期日只显示日期：后端给的是 `YYYY-MM-DD`，不要用 Date 做时区换算 */
function formatWhen(raw: string): string {
  const date = new Date(raw)
  if (Number.isNaN(date.getTime())) return raw || '—'
  return date.toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}
