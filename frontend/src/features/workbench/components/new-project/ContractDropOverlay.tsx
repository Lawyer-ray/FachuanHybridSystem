import { FileUp } from 'lucide-react'

import { INTAKE_ACCEPT } from './use-contract-intake'

/** 「docx / pdf / txt」——从 `accept` 派生，避免文案与可选类型各写一份 */
const TYPES_LABEL = INTAKE_ACCEPT.split(',')
  .map((ext) => ext.replace('.', ''))
  .join(' / ')

/**
 * 拖着合同文件悬在弹窗上时的提示层：铺满视口，正中一张卡写清「松手会发生什么」。
 *
 * ═══ 为什么整块面板都是投放区 ═══
 * 律师手上就摆着那份合同，他的预期是「拖进来」，不是「先找图标、再在系统对话框里翻三级目录」。
 * 投放区做小（只有输入框或只有那行提示）等于把「拖进来」变成一次失败尝试。
 *
 * ═══ 为什么是固定定位而不是贴住面板 ═══
 * 面板本身是滚动容器（矮屏下当事人多行必须能滚）。贴住面板的 `absolute inset-0` 会跟着
 * 内容滚走——律师滚到「收费」那一节再拖文件，提示层正好不在视野里。固定定位不参与滚动，
 * 而且拖拽期间这层提示本来就该是「整个窗口都收」，松手落在哪都进同一个入口。
 *
 * ═══ 两条必须 ═══
 * 1. `pointer-events-none`：它自己不能吃掉这条 drop（否则松手落在提示层上就什么也不发生）；
 * 2. `aria-hidden`：纯视觉反馈，读屏读到「松开即识别」反而没有可操作的对象。
 */
export function ContractDropOverlay() {
  return (
    <div
      aria-hidden
      className="pointer-events-none fixed inset-0 z-50 flex items-center justify-center bg-background/70 p-6"
    >
      <div className="flex flex-col items-center gap-1 rounded-panel border-2 border-dashed border-foreground/30 bg-card px-8 py-6 text-center shadow-sm">
        <FileUp className="size-5 text-muted-foreground" />
        <span className="text-small font-[600] text-foreground">松开即识别这份合同</span>
        <span className="text-meta text-muted-foreground">
          支持 {TYPES_LABEL} · 只用于本次解析，不会归到项目材料里
        </span>
      </div>
    </div>
  )
}
