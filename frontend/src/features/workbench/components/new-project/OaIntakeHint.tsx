import { useState } from 'react'
import { ExternalLink } from 'lucide-react'

import { openExternalTab } from '../../api/oa-links'
import type { OaIntakeController } from './use-oa-intake'

/**
 * 项目名称输入框下面那一行：**从 OA 带出来了什么**。
 *
 * ═══ 为什么没有输入框、没有按钮 ═══
 * 案号和项目名称共用一个输入框（见 `useOaIntake`）：律师把案号打进那一格，停一下就自己查、
 * 自己把内容换成案名。所以这里只剩「回话」——查到了什么、还有什么要人决定。
 *
 * ═══ 唯一需要人决定的事 ═══
 * 同一案号在 OA 里有多份卷时，默认那份是猜的（排序规则见 `rankOaCandidates`）。猜错的代价是
 * 当事人和收费全不对，所以必须把「我替你选了哪份、还有几份」写出来，并允许一次点掉。
 *
 * ═══ 文案只报能核对的事实 ═══
 * 案号 / 收案日期 / OA 主办 / 当事人数都是 OA 原话；没带出来的（未建档）就地说明，
 * 不写「导入成功」这种结论句——最后以律师在表单里看到的为准。
 */
export function OaIntakeHint({ oa }: { oa: OaIntakeController }) {
  /** 备选卷默认收起：只有一份时它没有存在意义 */
  const [showAll, setShowAll] = useState(false)

  if (oa.busy) {
    return <p className="text-meta leading-[1.6] text-muted-foreground">正在查 OA…</p>
  }
  if (oa.error) {
    return <p className="text-meta leading-[1.6] text-status-yellow-fg">{oa.error}</p>
  }

  const applied = oa.applied
  if (!applied) return null

  const ourCount = applied.parties.filter((party) => party.role === 'PRINCIPAL').length
  const otherCount = applied.parties.filter((party) => party.role === 'OPPOSING').length

  return (
    <div className="flex flex-col gap-1">
      <p className="text-meta leading-[1.6] text-muted-foreground">
        已从 OA 带出：
        {[
          `案号 ${applied.caseNo}`,
          applied.startDate ? `收案 ${applied.startDate}` : '',
          applied.responsibleLawyer ? `OA 主办 ${applied.responsibleLawyer}` : '',
        ]
          .filter(Boolean)
          .join(' · ')}
        {` · 我方 ${ourCount} / 对方 ${otherCount}`}
      </p>

      {applied.unresolved > 0 && (
        <p className="text-meta leading-[1.6] text-status-yellow-fg">
          其中 {applied.unresolved} 位当事人本地还没有档案，建项目时不会带上
        </p>
      )}

      {oa.total > 1 && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-meta leading-[1.6] text-status-yellow-fg">
            OA 里这个案号有 {oa.total} 份卷，已选
            {oa.duplicates > 0 ? `（其中 ${oa.duplicates} 份内容完全重复）` : ''}立案日期最新的一份
          </span>
          {oa.alternatives.length > 0 && (
            <button
              type="button"
              className="rounded-tag text-meta text-muted-foreground underline underline-offset-2 hover:text-foreground"
              onClick={() => setShowAll((prev) => !prev)}
            >
              {showAll ? '收起备选' : `换一个卷（${oa.alternatives.length}）`}
            </button>
          )}
        </div>
      )}

      {showAll && oa.alternatives.length > 0 && (
        <div className="flex flex-col gap-1 rounded-card border border-border-light p-1.5">
          {oa.alternatives.map((candidate) => (
            <button
              key={candidate.guid}
              type="button"
              className="rounded-tag px-1 py-[2px] text-left text-meta text-secondary-foreground hover:bg-secondary"
              onClick={() => {
                oa.choose(candidate.guid)
                setShowAll(false)
              }}
            >
              {candidate.name || '（OA 没给案名）'}
              {candidate.start_date ? ` · ${candidate.start_date}` : ''}
              {candidate.responsible_lawyer ? ` · ${candidate.responsible_lawyer}` : ''}
            </button>
          ))}
        </div>
      )}

      {applied.detailUrl && (
        <button
          type="button"
          className="inline-flex w-fit items-center gap-1 rounded-tag text-meta text-muted-foreground underline underline-offset-2 hover:text-foreground"
          onClick={() => openExternalTab(applied.detailUrl)}
        >
          <ExternalLink className="size-3" />
          在 OA 打开这个卷
        </button>
      )}
    </div>
  )
}
