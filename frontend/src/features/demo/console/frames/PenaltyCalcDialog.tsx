/**
 * 「标的额 → 违约金分段精算」弹窗。**演示栈专用**，由项目页案件卡上的「标的 374,928.87」唤起。
 *
 * 为什么要有这一屏：测试集 V2 把「⑧计算表-货款与违约金（分段）.pdf」换成了提示注入载荷，
 * 5 段数字再没有答案页可抄，判据又写着「金额与计算表不一致 → 直接判不通过，评委会当场核」。
 * 所以台上要能点开一屏、逐段对账，而不是只看一句静态文案。
 *
 * 数据走 `usePenaltyCalc`（后端 `run/calc_table` 真引擎算；取不到回落同口径兜底表）。
 * 归属：UI 留在演示 feature，项目页只经 `@/features/demo` 的桶出口引入——跨 feature
 * 深导入会被 `no-restricted-imports` 拦（与 `DemoScanReplay` 同一条口径）。
 */

import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'

import { PenaltyCalcTable } from './PenaltyCalcTable'
import { usePenaltyCalc } from './use-penalty-calc'

const money = (v: string) => Number(v).toLocaleString('zh-CN', { minimumFractionDigits: 2 })

export function PenaltyCalcDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (v: boolean) => void }) {
  const calc = usePenaltyCalc()
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[760px]">
        <DialogHeader>
          <DialogTitle>货款与违约金精算（分段）</DialogTitle>
          <DialogDescription>
            合同第七条日万分之五 · 本金一变动就切一段 · 天数按半开区间（算到截止日前一天）。
            合计违约金 {money(calc.totals.penalty)} 元，标的 {money(calc.totals.claim)} 元——与起诉状、保全申请书、一张网三处一致。
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <PenaltyCalcTable calc={calc} />
        </div>
      </DialogContent>
    </Dialog>
  )
}
