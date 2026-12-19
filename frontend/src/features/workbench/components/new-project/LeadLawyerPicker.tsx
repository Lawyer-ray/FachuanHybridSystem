import { LawyerSelect } from './LawyerSelect'
import { useLawyerChoices, type LawyerSource } from './use-lawyer-choices'

/**
 * 主办律师：建项目时**必须能选**，不能悄悄指派成「当前登录人」。
 *
 * 之前容器里是 `currentLawyerId()` 一路写死——律师替同事立项（或合伙人给团队立项）时，
 * 项目就挂在点鼠标的那个人名下，之后要改得进两个地方（合同 `lawyer_ids` + 案件指派）。
 * 默认值仍是当前登录人（绝大多数情况就是本人），只是允许改。
 *
 * 离线未传候选时不渲染；在线检索失败仍保留选中项和重试入口。
 */
export function LeadLawyerPicker({
  lawyers,
  value,
  onChange,
}: {
  lawyers: LawyerSource
  value: number | null
  onChange: (next: number) => void
}) {
  const choices = useLawyerChoices(lawyers, value == null ? [] : [value])
  if (!choices.remote && choices.options.length === 0) return null
  return (
    <div className="flex flex-col gap-1.5">
      <span className="text-small font-[600] text-secondary-foreground">主办律师</span>
      <LawyerSelect choices={choices} label="主办律师" value={value} onChange={onChange} />
    </div>
  )
}
