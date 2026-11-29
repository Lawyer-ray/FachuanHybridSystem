import { RevisionList, type ReviewRevision } from '@/features/contract-review'

import { DEMO_ACTORS, DEMO_TARGETS, type RevisionFixture } from '../../types'

/**
 * 右栏修订清单：把演示 fixture 映射成 contract-review 的 ReviewRevision，
 * 再交给真实的 RevisionList。
 *
 * 只补演示需要、而审查流水线没有的字段：author（显示「谁提的」）、ordinal/kind；
 * 其余原样透传。`id` 保留 fixture id，所以 onDecide/onLocate 回传的就是 revision.id。
 * 演示数据没有文档位置（paragraph_index=-1），定位按钮只闪高亮、不跳编辑器。
 */
export function RevisionRail({
  revisions,
  busyId,
  onDecide,
  onLocate,
  demoIdOf,
}: {
  revisions: RevisionFixture[]
  /** 正在等决策回执的那条（fixture id）；无请求时传 null */
  busyId: string | null
  onDecide: (id: string, action: 'accept' | 'reject', reason?: string) => void
  onLocate: (id: string) => void
  /** 行 / 按钮的 data-demo 前缀；默认旧的 somchai/ai，可换成 review-item-1/2/3 */
  demoIdOf: (rev: ReviewRevision) => string
}) {
  const items = revisions.map(toReviewRevision)
  return (
    <div
      data-demo={DEMO_TARGETS.reviewRail}
      className="flex h-full min-h-0 flex-col overflow-hidden rounded-[12px] border border-border bg-card shadow-sm"
    >
      <RevisionList
        items={items}
        busyId={busyId}
        onDecide={(rev, action, reason) => onDecide(rev.id, action, reason)}
        onLocate={(rev) => onLocate(rev.id)}
        demoIdOf={demoIdOf}
      />
    </div>
  )
}

function toReviewRevision(fixture: RevisionFixture, index: number): ReviewRevision {
  return {
    id: fixture.id,
    ordinal: index + 1,
    kind: 'risk',
    severity: fixture.severity,
    title: fixture.title,
    original: fixture.original,
    suggested: fixture.suggested,
    reason: fixture.reason,
    paragraph_index: -1,
    status: fixture.status,
    reject_reason: '',
    author: DEMO_ACTORS[fixture.author].name,
  }
}
