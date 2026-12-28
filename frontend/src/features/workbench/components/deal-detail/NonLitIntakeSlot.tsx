import { useState } from 'react'
import { toast } from 'sonner'

import {
  confirmIntake,
  confirmProposal,
  dismissIntake,
  dismissProposal,
  loadIntakes,
  loadProposals,
  saveIntakes,
  saveProposals,
  type PendingIntake,
  type ProgressProposal,
} from './nonlit-intake'
import { NonlitIntakePanel } from './NonlitIntakePanel'
import { NonlitProposalCards } from './NonlitProposalCards'

/**
 * 非诉项目详情页的「待确认队列」插槽（自包含：状态 + 本地存储都在这里）。
 *
 * 为什么单独成文件而不把状态挂进 `NonLitDetailPage`：页面本体已 432 行，贴 450 行
 * 硬红线（eslint max-lines），这层状态又不依赖页面任何 hook——做成无参 slot 后，
 * 页面只需 1 行 import + 两处各 1 行 JSX。
 *
 * 数据源：后端未提供 `/api/contracts/<id>/intakes` 与 `/proposals` 端点，当前回退
 * localStorage（默认空列表，不造假数据）；确认 / 忽略 / 应用改的都是本地状态并按
 * 版本化键写回。端点上线后把 load/save 换成请求即可，纯函数与面板组件都不用动。
 */

/** 待确认来件队列插槽（放在工作台 / 服务事项流之前的「待确认」位置） */
export function NonLitIntakeSlot() {
  const [intakes, setIntakes] = useState<PendingIntake[]>(() => loadIntakes())

  const handleConfirm = (id: string, target?: string) => {
    const next = confirmIntake(intakes, id, target)
    setIntakes(next)
    saveIntakes(next)
    toast.success('已确认入台账')
  }

  const handleDismiss = (id: string) => {
    const next = dismissIntake(intakes, id)
    setIntakes(next)
    saveIntakes(next)
  }

  return <NonlitIntakePanel intakes={intakes} onConfirm={handleConfirm} onDismiss={handleDismiss} />
}

/** 待确认推进建议卡插槽（放在阶段 / 服务事项区下方） */
export function NonLitProposalSlot() {
  const [proposals, setProposals] = useState<ProgressProposal[]>(() => loadProposals())

  const handleApply = (id: string) => {
    const next = confirmProposal(proposals, id)
    setProposals(next)
    saveProposals(next)
    toast.success('已应用推进建议')
  }

  const handleDismiss = (id: string) => {
    const next = dismissProposal(proposals, id)
    setProposals(next)
    saveProposals(next)
  }

  return <NonlitProposalCards proposals={proposals} onApply={handleApply} onDismiss={handleDismiss} />
}
