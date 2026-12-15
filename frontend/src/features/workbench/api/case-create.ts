import type { CaseListItem } from '../types'
import { casesApi } from './client'

/**
 * 在既有项目下新建一个程序案件（项目页「＋ 新建X案件」）。
 *
 * 走 `POST /cases/cases/full` 而不是精简版 `/cases`：法院在案件上不是标量字段，
 * 而是 `supervising_authorities` 子表（详情页 `c.auth` 取的就是它第一行），
 * 只有 full 版能在建案的同一次请求里把法院一起落下来；分两次建会出现
 * 「案卡先没有法院、刷新后才有」的空窗。
 *
 * **`contract_id` 是这条链路的命门**：后端 `CaseCommandService.create_case`
 * 拿它校验合同、并按合同勾选的代理阶段校验 `current_stage`。本仓库的
 * `CaseIn` 原本没声明这个字段（ModelSchema 白名单里没有 FK），已补上；
 * 少了它建出来的案件会挂空合同，项目页直接看不见。
 *
 * 另外两条实测口径：
 * - 合同必须 `status=active`，否则后端回「合同未激活」（未盖章项目要先在编辑页改状态）；
 * - `current_stage` 必须属于该合同的 `representation_stages`，否则回「当前阶段必须属于代理阶段集合」。
 *   所以这里只发调用方给的那个阶段（项目页给的是「合同勾选、尚未立案」的下一程序）。
 */
export async function createCaseUnderContract(input: {
  contractId: number
  name: string
  /**
   * 阶段代码（first_trial / second_trial / enforcement …）。
   *
   * **可空**：涉外商事（intl）是诉讼类但没有可用阶段（`DEFAULT_STAGES_BY_CASE_TYPE.intl = []`），
   * 常法/专项更没有。必填会让这些案型的子项目建不出来——而“没有阶段”本身
   * 就是一个合法事实，不该用 `first_trial` 这种假值填上（后端会以
   * “当前阶段必须属于代理阶段集合” 回 400）。
   */
  stage?: string
  /** 合同类型代码；与合同一致时阶段校验才过得去 */
  caseType?: string | null
  cause?: string
  targetAmount?: number | null
  /** 主管机关（法院 / 仲裁委）名称；空则不建子表记录 */
  court?: string
  /** 建档后后端会自动补建档编号 */
  isFiled?: boolean
  /**
   * 前序案件 id（血缘）。**只在来源唯一时给**：从某张案件卡发起就是它的 id；
   * 从页头建、或上一阶段本身分叉（两个一审各进各的执行）时传 null/不传——
   * 推到哪个都是猜，猜错比空着贵（顶部分线会画错，而且不报错）。
   */
  previousCaseId?: number | null
  /**
   * 收案日期（YYYY-MM-DD）。不传 = 后端默认今天。
   * 二审/执行常要回填真实收案日，所以这一项给到表单里，而不是建完再改
   * （`CaseUpdate` 也没有这个字段，建完就改不了了）。
   */
  startDate?: string
  /**
   * 案组标识（`Case.group_key`）：同 key 视为同一案组——系列案 / 一案多分支。
   *
   * 建项目时想一次归组必须在这里传：后端 `CaseIn` 已补上该字段，在此之前
   * API 层根本写不进去（只有归档/复制路径会在后端内部拷它）。
   */
  groupKey?: string
  /** 案组名（`Case.group_name`）：系列案时的人读短名，单案留空 */
  groupName?: string
  /**
   * 建案时一并落的案号（`case_numbers[].number`）。
   *
   * 后端此前在 `CaseCreateFull` 里声明了这个字段却没消费，传了也静默丢失；
   * 现在 handler → workflow → repo 已打通，所以这里可以放心给。
   * 对话框暂时不暴露这一格（判立案的案子通常已经知道案号，但新委托多半还没有），
   * 留给从立案通知批量建案的调用方用。
   */
  caseNumbers?: string[]
  /**
   * 指派律师（`assignments[].lawyer_id`）。
   *
   * **不传不等于「无所谓」**：`cases/full` 不会自动继承合同上的律师，空空如也就是案件建出来
   * 没有主办人（案件列表里那一列是空的）。所以调用方至少要给一个，通常就是项目主办律师。
   */
  lawyerIds?: number[]
}): Promise<CaseListItem> {
  return casesApi
    .post('cases/full', {
      json: {
        case: {
          name: input.name,
          contract_id: input.contractId,
          status: 'active',
          ...(input.stage ? { current_stage: input.stage } : {}),
          ...(input.caseType ? { case_type: input.caseType } : {}),
          ...(input.cause ? { cause_of_action: input.cause } : {}),
          ...(input.targetAmount != null ? { target_amount: input.targetAmount } : {}),
          ...(input.isFiled ? { is_filed: true } : {}),
          ...(input.startDate ? { start_date: input.startDate } : {}),
          ...(input.previousCaseId != null ? { previous_case_id: input.previousCaseId } : {}),
          ...(input.groupKey ? { group_key: input.groupKey } : {}),
          ...(input.groupName ? { group_name: input.groupName } : {}),
        },
        ...(input.court ? { supervising_authorities: [{ name: input.court }] } : {}),
        ...(input.lawyerIds?.length ? { assignments: input.lawyerIds.map((id) => ({ lawyer_id: id })) } : {}),
        ...(input.caseNumbers?.length
          ? { case_numbers: input.caseNumbers.filter((n) => n.trim()).map((n) => ({ number: n.trim() })) }
          : {}),
      },
    })
    .json<CaseListItem>()
}
