import { stageOptionsFor } from '../../contract-enums'
import { resolveStages } from './stage-selection'

/**
 * 新建项目时的「代理阶段」一排 chip。
 *
 * ═══ 选项为什么按案型过滤 ═══
 * 只出**当前案型可用**的阶段（`stageOptionsFor` 镜像后端 `business_config.CASE_STAGES`）：
 * 给民商事摆上「侦查」、给刑事摆上「执行」，点了提交就是 400，比不摆更糟。
 * `intl / special / advisor` 在后端没有任何可用阶段 —— 这一排整个不出。
 *
 * ═══ 默认值 ═══
 * 没动过 chip（`value == null`）就跟该案型的默认集：空集的项目在项目页推不出「下一步」，
 * 等于建了个死项目（见 `DEFAULT_STAGES_BY_CASE_TYPE` 的头注释）。动过之后就尊重手选，
 * 包括「全取消」——项目页可以再改回来。
 */

export function StageChips({
  caseType,
  value,
  onChange,
}: {
  /** 合同类型（`civil` / `criminal` / …）：决定这一排出哪些阶段 */
  caseType: string
  /** null = 律师没动过，跟着默认集走 */
  value: string[] | null
  onChange: (next: string[]) => void
}) {
  const options = stageOptionsFor(caseType)
  if (options.length === 0) return null
  const active = resolveStages(caseType, value)

  return (
    <div className="flex flex-col gap-1.5">
      <span className="text-small font-[600] text-secondary-foreground">代理阶段</span>
      <div role="group" aria-label="代理阶段" className="flex flex-wrap gap-1">
        {options.map((o) => {
          const on = active.includes(o.code)
          return (
            // 无障碍名带前缀：「劳动仲裁」「一审」这些阶段名与**类型 chip** 同名
            // （类型里的劳动仲裁 = case_type），不留前缀就有两个同名按钮，读屏分不清
            <button
              key={o.code}
              type="button"
              aria-label={`代理阶段 ${o.label}`}
              aria-pressed={on}
              onClick={() => onChange(on ? active.filter((c) => c !== o.code) : [...active, o.code])}
              className={
                'h-6 rounded-tag border px-1.5 text-meta transition-colors pointer-coarse:h-11 pointer-coarse:px-3 ' +
                (on
                  ? 'border-foreground/40 bg-secondary font-[600] text-foreground'
                  : 'border-border text-muted-foreground hover:border-foreground/25')
              }
            >
              {o.label}
            </button>
          )
        })}
      </div>
    </div>
  )
}
