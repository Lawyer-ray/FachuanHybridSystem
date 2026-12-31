import { useCallback, type Dispatch, type SetStateAction } from 'react'

import { resolveStages } from './stage-selection'
import type { ContractIntakeApply } from './use-contract-intake'
import type { OaIntakeApply } from './oa-intake'
import type { PartyRole } from './PartyChips'
import type { FeeDraft } from './FeeClauseField'
import type { CaseType } from './TypePicker'

/**
 * 「外部来源 → 这张表单」的两个入口（合同文件识别 / OA 案号带出）**一处收口**。
 *
 * ═══ 为什么要收口 ═══
 * 旧版（`components/NewProjectDialog.tsx`）把草稿存成独立状态、提交走另一条出口，于是屏幕上
 * 看到的 A 和落库的 B 不是一回事。新版只有一张表单，任何来源都只是**填格子**：填进来什么，
 * 律师就在界面上看到什么、改什么，最后就落什么。两个来源的规则也必须一致（见下），
 * 摆在一起才不会只改一边。
 *
 * ═══ 两条来源共用的三条规则 ═══
 * 1. **名称照填**：上传合同 / 输入 OA 案号都是明确动作，律师就是想让来源决定这一句；
 * 2. **类型算「手选」**（`caseTypePicked`）：否则刚填进来的名字会被案型推断重新推一遍，
 *    把来源给的类型冲掉；
 * 3. **只覆盖来源给了的格子**，认不出的一律保留律师已填的内容（金额 / 条款 / 风险比例）。
 */
/** 新建项目表单里的三个日期格（ISO；空串 = 没填） */
export interface NewProjectDates {
  startDate: string
  endDate: string
  specifiedDate: string
}

export const EMPTY_DATES: NewProjectDates = { startDate: '', endDate: '', specifiedDate: '' }

export function useFormFills({
  activeCaseType,
  applyParsedParties,
  setOaOwnsParties,
  setName,
  setCaseType,
  setCaseTypePicked,
  setPickedStages,
  setFee,
  setDates,
}: {
  /** 当前生效的案型（手选优先，否则推断值）：判断 OA 给的阶段是否可用时要它 */
  activeCaseType: CaseType
  /** 当事人整批进名册（同名行只补 id / 改身份，见 `usePartyRoster.addParty`） */
  applyParsedParties: (list: ReadonlyArray<{ name: string; role?: PartyRole; clientId: number | null }>) => void
  /** OA 给了当事人清单后，名册就归 OA 管，不再从案名里猜一遍 */
  setOaOwnsParties: (owned: boolean) => void
  setName: Dispatch<SetStateAction<string>>
  setCaseType: Dispatch<SetStateAction<CaseType>>
  setCaseTypePicked: Dispatch<SetStateAction<boolean>>
  setPickedStages: Dispatch<SetStateAction<string[] | null>>
  setFee: Dispatch<SetStateAction<FeeDraft>>
  /** 服务期起止 / 签约日期（ISO，空串 = 保留原值）；合同识别与 OA 共用 */
  setDates: Dispatch<SetStateAction<NewProjectDates>>
}) {
  /** 合同文件识别出的草稿（`mapIntakeDraft` 已把代码值收窄，认不出的是 null / 空串） */
  const applyIntake = useCallback(
    (apply: ContractIntakeApply) => {
      if (apply.name) setName(apply.name)
      if (apply.caseType) {
        setCaseType(apply.caseType)
        setCaseTypePicked(true)
      }
      setFee((prev) => ({
        mode: apply.feeMode ?? prev.mode,
        fixedAmount: apply.fixedAmount || prev.fixedAmount,
        riskRate: prev.riskRate,
        customTerms: apply.customTerms || prev.customTerms,
      }))
      // 合同正文写了服务期/签约日就必须回填：以前这里把日期整块丢了，
      // 建出的项目 start_date/end_date 恒空、specified_date 恒落“今天”
      setDates((prev) => ({
        startDate: apply.startDate || prev.startDate,
        endDate: apply.endDate || prev.endDate,
        specifiedDate: apply.specifiedDate || prev.specifiedDate,
      }))
      if (apply.parties.length > 0) applyParsedParties(apply.parties)
    },
    [applyParsedParties, setCaseType, setCaseTypePicked, setDates, setFee, setName],
  )

  /** OA 案件详情（`mapOaPreview` 已把收费 / 阶段 / 当事人整形好） */
  const applyOa = useCallback(
    (apply: OaIntakeApply) => {
      if (apply.name) setName(apply.name)
      if (apply.caseType) {
        setCaseType(apply.caseType)
        setCaseTypePicked(true)
      }
      /**
       * OA 给了阶段就落到 chip 上（同样算「手选」，之后改案型也不会被默认集盖回去）。
       *
       * 但 OA 的「案件阶段」是自由文本、与「案件类别」并不联动（民商事的卷里写着
       * 「劳动仲裁」是常事）。对不上该案型的可用阶段时**不写空集**：空集的阶段等于
       * 项目页推不出「下一步」的死项目，那种情况退回该案型的默认集。
       */
      if (apply.stages) {
        const usable = resolveStages(apply.caseType ?? activeCaseType, apply.stages)
        if (usable.length > 0) setPickedStages(usable)
      }
      setFee((prev) => ({
        mode: apply.feeMode ?? prev.mode,
        fixedAmount: apply.fixedAmount || prev.fixedAmount,
        riskRate: prev.riskRate,
        customTerms: apply.customTerms || prev.customTerms,
      }))
      // OA 的收案日期落到同一组日期格：表单里看得见、改得动，提交不再绕过它
      if (apply.startDate) setDates((prev) => ({ ...prev, startDate: apply.startDate! }))
      setOaOwnsParties(apply.parties.length > 0)
      if (apply.parties.length > 0) applyParsedParties(apply.parties)
    },
    [
      activeCaseType,
      applyParsedParties,
      setCaseType,
      setCaseTypePicked,
      setDates,
      setFee,
      setName,
      setOaOwnsParties,
      setPickedStages,
    ],
  )

  return { applyIntake, applyOa }
}
