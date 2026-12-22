import { Input } from '@/components/ui/input'

import type { NewProjectDates } from './use-form-fills'

/**
 * 新建项目的三格日期：项目日期（收案/指定）、服务期开始、服务期结束。
 *
 * ═══ 为什么必须摆在表单里 ═══
 * 合同识别的草稿本来就会回填起止日与签约日，但以前日期只存在于 hook 内部、表单上没有
 * 任何控件，提交时也只带 OA 的 startDate——结果识别出的服务期被静默丢掉，库里
 * `start_date/end_date` 全是 NULL、`specified_date` 恒落保存当天（律师看到的「日期填错」）。
 * 现在三格可见可改：合同识别 / OA 带出的日期都写进同一份表单状态，提交原样带走。
 */
export function ProjectDatesRow({
  dates,
  onChange,
}: {
  dates: NewProjectDates
  onChange: (next: NewProjectDates) => void
}) {
  return (
    <div className="grid grid-cols-3 gap-2 max-[560px]:grid-cols-1">
      <label className="flex flex-col gap-1">
        <span className="text-meta font-[600] text-secondary-foreground">项目日期</span>
        <Input
          type="date"
          aria-label="项目日期"
          value={dates.specifiedDate}
          onChange={(e) => onChange({ ...dates, specifiedDate: e.target.value })}
        />
      </label>
      <label className="flex flex-col gap-1">
        <span className="text-meta font-[600] text-secondary-foreground">服务期开始</span>
        <Input
          type="date"
          aria-label="服务期开始"
          value={dates.startDate}
          onChange={(e) => onChange({ ...dates, startDate: e.target.value })}
        />
      </label>
      <label className="flex flex-col gap-1">
        <span className="text-meta font-[600] text-secondary-foreground">服务期结束</span>
        <Input
          type="date"
          aria-label="服务期结束"
          value={dates.endDate}
          onChange={(e) => onChange({ ...dates, endDate: e.target.value })}
        />
      </label>
    </div>
  )
}
