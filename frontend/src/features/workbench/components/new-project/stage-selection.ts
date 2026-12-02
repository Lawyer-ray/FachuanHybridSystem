import { DEFAULT_STAGES_BY_CASE_TYPE, stageOptionsFor } from '../../contract-enums'

/**
 * 新建项目「代理阶段」的取值规则（纯函数，给 `StageChips` 与提交载荷共用一份）。
 *
 * 两个必须由这里守住的口径：
 * 1. **没选过 = 默认集**（`value == null`）：空集的项目在项目页推不出「下一步」，
 *    等于建了个死项目，理由见 `DEFAULT_STAGES_BY_CASE_TYPE` 的头注释；
 * 2. **只带当前案型认的阶段**：后端按 `case_type` 校验阶段（`business_config.CASE_STAGES`），
 *    换案型后残留在手选里的旧代码必须过滤掉，否则提交必 400。
 */
export function resolveStages(caseType: string, value: string[] | null): string[] {
  const options = stageOptionsFor(caseType)
  const base = value ?? DEFAULT_STAGES_BY_CASE_TYPE[caseType] ?? []
  return base.filter((code) => options.some((o) => o.code === code))
}
