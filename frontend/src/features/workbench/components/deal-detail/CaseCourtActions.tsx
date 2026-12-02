import { useState } from 'react'

import { runCourtStep, startFiling, syncYizhangwangCase } from '../../api'
import { ActionButton } from './ui'

/**
 * 案件卡上的法院两步：立案（**真提交**）与同步案号。
 *
 * ═══ 为什么单独一个组件 ═══
 * 这两步会把案件真的提交到法院，点下去到回执之间必须锁住按钮——手一抖双击就是两次
 * 真提交，法院侧没有幂等键兜底。这把锁是纯交互状态，摆进 `CaseSection` 只会让那张
 * 卡片为一个按钮细节多背一份 state 和两处分支。
 *
 * ═══ 锁的粒度是「动作 id」而不是布尔 ═══
 * 两步共用同一把锁（同一时刻只跑一件），但按钮文案要说得清是哪一步在跑
 * （`立案中…` / `同步中…`）：都变成灰按钮时，律师分不清「在跑」还是「点坏了」。
 *
 * 回执口径（成功 / 失败原话 + 成功后重取）不在这里，全交给 `runCourtStep`
 * （见 `api/court-actions.ts` 的同名注释）。
 */
type CourtStepId = 'filing' | 'sync'

export function CaseCourtActions({
  caseId,
  onDone,
}: {
  caseId: number
  /** 回执成功后重取合同 + 案件（案号与审判组织成员是后端回填的，不重取界面不变） */
  onDone?: () => void
}) {
  const [pending, setPending] = useState<CourtStepId | null>(null)

  function run(
    id: CourtStepId,
    step: () => Promise<{ success?: boolean; message?: string | null }>,
    fallback: string,
  ) {
    setPending(id)
    runCourtStep(
      // finally 在 runCourtStep 的 then/catch 之后跑：回执先上屏，再解锁按钮
      () => step().finally(() => setPending(null)),
      fallback,
      onDone,
    )
  }

  return (
    <>
      <ActionButton
        sm
        disabled={pending !== null}
        onClick={() =>
          run(
            'filing',
            () => startFiling({ caseId }),
            '立案提交失败：缺一张网账号、未设管辖法院，或法院自动化插件未安装',
          )
        }
        title="通过一张网把本案提交到法院（真提交；缺账号 / 未设管辖法院会当场报原因）"
      >
        {pending === 'filing' ? '立案中…' : '立案'}
      </ActionButton>
      <ActionButton
        sm
        disabled={pending !== null}
        onClick={() =>
          run('sync', () => syncYizhangwangCase(caseId), '同步案号失败：缺一张网ID、缺一张网账号，或同步插件未安装')
        }
        title="从一张网回填本案案号与审判组织成员（幂等；需先在案件上填好「一张网ID」）"
      >
        {pending === 'sync' ? '同步中…' : '同步案号'}
      </ActionButton>
    </>
  )
}
