import { useEffect } from 'react'
import { Link } from 'react-router'

import { tools } from '@/app/paths'
import { PANEL } from '../ui'
import { CourtSmsCard } from './tools/CourtSmsCard'
import { DocParseCard } from './tools/DocParseCard'
import { DocToolCard } from './tools/DocToolCard'
import { RenewalCard } from './tools/RenewalCard'

/**
 * 快捷工具坞：收法院短信 / 文书转换（要素式 ⇄ DOC 转 DOCX）/ 文档解析 / 续封申请书。
 * 四张卡各自对接真实后端（路径见 tools/ 内各组件的 api 注释），不搞假提交。
 *
 * 要素式转换与 DOC 转 DOCX 合并成一张卡（`DocToolCard` 卡头切换）：两张卡里都只有
 * 一个下拉/文件框 + 一个按钮，并排摆着大半是空白，合并后工具坞多出一整列宽度。
 *
 * 文档解析卡接的是后台「文档解析工作台」同一套能力（MinerU / TextinParse / 本地），
 * 把原本只能进 admin 的上传解析搬到首页，律师不必为解析一份文书去登后台。
 *
 * 首页（日历下方）与 /tools 页共用本组件；`showAllLink` 仅首页传 true，在标题行
 * 右侧给出「全部工具 →」入口跳 /tools（/tools 页自身不重复显示自跳转）。
 */
export interface ToolDockProps {
  /** 在标题行右侧显示「全部工具 →」入口（仅首页传 true） */
  showAllLink?: boolean
}

export function ToolDock({ showAllLink = false }: ToolDockProps) {
  // 全局拦截文件拖放的浏览器默认行为：不接卡的角落拖文件会整页跳到文件预览
  // （表现即「屏幕闪一下」）；卡片各自接管自己范围内的 drop
  useEffect(() => {
    const prevent = (e: DragEvent) => {
      if (e.dataTransfer?.types.includes('Files')) e.preventDefault()
    }
    window.addEventListener('dragover', prevent)
    window.addEventListener('drop', prevent)
    return () => {
      window.removeEventListener('dragover', prevent)
      window.removeEventListener('drop', prevent)
    }
  }, [])

  return (
    <section className={`${PANEL} mt-5 px-4 pb-[18px]`}>
      <div className="flex items-center gap-2.5 py-[13px]">
        <b className="text-body font-semibold">快捷工具</b>
        <span className="text-meta text-muted-foreground">收案 · 文书 · 解析，不用进后台</span>
        {showAllLink && (
          <Link
            to={tools()}
            className="ml-auto flex-none text-meta text-secondary-foreground underline underline-offset-2"
          >
            全部工具 →
          </Link>
        )}
      </div>
      {/* 列数按本栏容器净宽（外层左栏 @container）。平板横屏 1138×615 双栏后左栏净宽
          770（右栏已收窄到 280，见 HomePage），旧三档（620 两列 / 920 三列 / 1180 四列）
          在这里只能排 2 列、4 张卡占 548px 高。
          现在：520 起两列、680 起直接四列。每个 cell 自己包一层 `@container`，卡片宽度
          <280px（四列并排 ~175–276px）时 ToolShell 的 `@max-[280px]:` 自动切紧凑样式
          （缩内边距/图标、标题换行、历史按钮缩图标、隐藏右侧提示小字），不会出现
          「DOC 转 DO…」这类截断；>280px 的宽屏卡自动回到常规样式。
          不把 @container 放在卡片根节点上——容器查询只能查后代，查不到自身。 */}
      {/* 手机（容器 <520px）：四张卡单列竖排 ~900px，把「今日」推到第三屏。
          改成横向 snap 滚动（每卡 78% 宽，露一角下一张 = 可横滑的视觉提示），
          高度只取最高那张卡，一屏内就能看到「今日」。
          ≥520px 仍是网格（两列 / 四列，见上方注释），布局不变。 */}
      <div className="grid grid-cols-1 gap-3 @min-[520px]:grid-cols-2 @min-[680px]:grid-cols-4 @max-[519px]:-mx-4 @max-[519px]:flex @max-[519px]:snap-x @max-[519px]:snap-mandatory @max-[519px]:scroll-px-4 @max-[519px]:gap-3 @max-[519px]:overflow-x-auto @max-[519px]:overscroll-x-contain @max-[519px]:px-4 @max-[519px]:pb-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        <div className="@container min-w-0 @max-[519px]:w-[78%] @max-[519px]:flex-none @max-[519px]:snap-start">
          <CourtSmsCard />
        </div>
        <div className="@container min-w-0 @max-[519px]:w-[78%] @max-[519px]:flex-none @max-[519px]:snap-start">
          <DocToolCard />
        </div>
        <div className="@container min-w-0 @max-[519px]:w-[78%] @max-[519px]:flex-none @max-[519px]:snap-start">
          <DocParseCard />
        </div>
        <div className="@container min-w-0 @max-[519px]:w-[78%] @max-[519px]:flex-none @max-[519px]:snap-start">
          <RenewalCard />
        </div>
      </div>
    </section>
  )
}
