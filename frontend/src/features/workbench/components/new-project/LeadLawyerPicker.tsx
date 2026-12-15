import type { LawyerListItem } from '../../types'

/**
 * 主办律师：建项目时**必须能选**，不能悄悄指派成「当前登录人」。
 *
 * 之前容器里是 `currentLawyerId()` 一路写死——律师替同事立项（或合伙人给团队立项）时，
 * 项目就挂在点鼠标的那个人名下，之后要改得进两个地方（合同 `lawyer_ids` + 案件指派）。
 * 默认值仍是当前登录人（绝大多数情况就是本人），只是允许改。
 *
 * 列表为空（接口没通）时**不渲染**，而不是画一个空下拉：宁可退回「默认指派给本人」，
 * 也不让律师面对一个选不了东西的框。
 */
export function LeadLawyerPicker({
  lawyers,
  value,
  onChange,
}: {
  lawyers: LawyerListItem[]
  value: number | null
  onChange: (next: number) => void
}) {
  if (lawyers.length === 0) return null
  return (
    <div className="flex flex-col gap-1.5">
      <span className="text-small font-[600] text-secondary-foreground">主办律师</span>
      <select
        aria-label="主办律师"
        className="h-9 w-full rounded-ctl border border-border-default bg-surface px-2 text-small"
        value={value ?? ''}
        onChange={(e) => onChange(Number(e.target.value))}
      >
        {lawyers.map((l) => (
          <option key={l.id} value={l.id}>
            {l.real_name || `律师 #${l.id}`}
          </option>
        ))}
      </select>
    </div>
  )
}
