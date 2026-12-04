/**
 * 「最近动态」摘要：三行回答「这个人最近发生了什么」（建档→最近更新→最近项目→最近证件），
 * 挂在变更历史 tab 顶部。
 *
 * **不发新请求**：建档/更新时间、最近一个项目、最近一张证件全部来自父级已有的
 * `PartyDetail` 与 `PartyRelations`。为这三行另开一把端点，等于让历史 tab 多等一次往返，
 * 而这里要回答的只是「先看哪一眼」。
 *
 * 字段口径：
 * - 项目取 `relations.contracts[0]`：与「项目」tab 的第一行同源，不在这里另算一次「最近」；
 * - 证件取 `party.identity_docs[0]`：没有证件时整行不显示——「无证件」不是动态，
 *   让它占掉一行反而把真正的变化挤下去。
 */

import { Link } from 'react-router'

import { projectDetail } from '@/app/paths'
import { friendlyTime } from '@/lib/format'

import type { PartyDetail, PartyRelations } from '../../types'

export function ActivitySummary({ party, relations }: { party: PartyDetail; relations: PartyRelations }) {
  const latestContract = relations.contracts[0]
  const latestDoc = party.identity_docs[0]

  return (
    <div className="border-b border-border-light bg-secondary/25 px-4 py-2.5">
      <div className="text-[11px] font-[550] text-muted-foreground">最近动态</div>
      <div className="mt-1 flex flex-col gap-[3px] text-[12px]">
        <div className="flex flex-wrap items-baseline gap-x-2">
          <span className="flex-none text-muted-foreground">建档</span>
          <span className="text-secondary-foreground tabular-nums">
            {friendlyTime(party.created_at, { fallback: party.created_at || '—' })}
          </span>
          <span className="text-muted-foreground">·</span>
          <span className="flex-none text-muted-foreground">最近更新</span>
          <span className="text-secondary-foreground tabular-nums">
            {friendlyTime(party.updated_at, { fallback: party.updated_at || '—' })}
          </span>
        </div>

        <div className="flex flex-wrap items-baseline gap-x-2">
          <span className="flex-none text-muted-foreground">最近项目</span>
          {latestContract ? (
            <>
              <Link
                to={projectDetail(latestContract.id)}
                className="min-w-0 break-words border-b border-dashed border-muted-foreground/60 text-foreground hover:border-foreground"
              >
                {latestContract.name}
              </Link>
              {latestContract.manager_name ? (
                <span className="text-muted-foreground">主办 {latestContract.manager_name}</span>
              ) : null}
            </>
          ) : (
            <span className="text-muted-foreground">还没有关联项目</span>
          )}
        </div>

        {latestDoc ? (
          <div className="flex flex-wrap items-baseline gap-x-2">
            <span className="flex-none text-muted-foreground">最近新增证件</span>
            <span className="text-secondary-foreground">
              {latestDoc.doc_type_label || latestDoc.doc_type}
            </span>
            <span className="text-muted-foreground tabular-nums">
              {friendlyTime(latestDoc.uploaded_at, { else: 'md', fallback: latestDoc.uploaded_at })}
            </span>
          </div>
        ) : null}
      </div>
    </div>
  )
}
