import { lazy, Suspense } from 'react'

import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog'

/**
 * 顶部导航「工具」下拉菜单的四个快捷工具弹窗宿位。
 *
 * ═══ 为什么单独一个文件 ═══
 * `AppNavbar` 已是 390+ 行的壳层组件（文件规模红线 450 行），四个工具卡的
 * 懒加载与弹窗壳只负责「点开哪个工具就从哪加载」，所以按职责抽出来：
 * 导航栏只持有 `tool` 状态并把菜单项 onSelect 接进来。
 *
 * ═══ 为什么是动态 import ═══
 * 壳层是全站首屏 chunk。四个工具卡走 `@/features/tools` 桶出口的**动态 import**：
 * 桶出口自身虽是静态模块，但被 `import()` 包住后只落在按需 chunk 里，
 * 不会把工具域（及 /tools 页）钉进首屏；未打开任何工具时不挂载、不拉 chunk。
 * 从桶出口而不是内部文件取，符合 feature 边界（eslint no-restricted-imports）。
 */
export type NavbarToolKey = 'courtSms' | 'docTool' | 'docParse' | 'renewal'

const loadTools = () => import('@/features/tools')

const TOOL_CARDS = {
  courtSms: {
    title: '收法院短信',
    Card: lazy(() => loadTools().then((m) => ({ default: m.CourtSmsCard }))),
  },
  docTool: {
    title: '文书转换',
    Card: lazy(() => loadTools().then((m) => ({ default: m.DocToolCard }))),
  },
  docParse: {
    title: '文档解析',
    Card: lazy(() => loadTools().then((m) => ({ default: m.DocParseCard }))),
  },
  renewal: {
    title: '续封申请书',
    Card: lazy(() => loadTools().then((m) => ({ default: m.RenewalCard }))),
  },
} as const

export function NavbarToolsDialog({
  tool,
  onClose,
}: {
  tool: NavbarToolKey | null
  onClose: () => void
}) {
  if (!tool) return null
  const { title, Card } = TOOL_CARDS[tool]
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
    >
      <DialogContent className="flex max-h-[calc(var(--app-vh)*90)] w-full max-w-2xl flex-col overflow-y-auto p-4 sm:max-w-2xl">
        {/* 工具卡自带可见标题；这里补读屏用的弹窗名，否则 Radix 会报缺 DialogTitle */}
        <DialogTitle className="sr-only">{title}</DialogTitle>
        <Suspense fallback={null}>
          <Card />
        </Suspense>
      </DialogContent>
    </Dialog>
  )
}
