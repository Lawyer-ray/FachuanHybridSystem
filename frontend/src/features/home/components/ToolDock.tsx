import { useEffect } from 'react'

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
 */
export function ToolDock() {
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
      </div>
      {/* 列数按本栏容器净宽（外层左栏 @container）。平板横屏 1138×615 双栏后左栏净宽
          770（右栏已收窄到 280，见 HomePage），旧三档（620 两列 / 920 三列 / 1180 四列）
          在这里只能排 2 列、4 张卡占 548px 高。
          现在：520 起两列、680 起直接四列。每个 cell 自己包一层 `@container`，卡片宽度
          <280px（四列并排 ~175–276px）时 ToolShell 的 `@max-[280px]:` 自动切紧凑样式
          （缩内边距/图标、标题换行、历史按钮缩图标、隐藏右侧提示小字），不会出现
          「DOC 转 DO…」这类截断；>280px 的宽屏卡自动回到常规样式。
          不把 @container 放在卡片根节点上——容器查询只能查后代，查不到自身。 */}
      <div className="grid grid-cols-1 gap-3 @min-[520px]:grid-cols-2 @min-[680px]:grid-cols-4">
        <div className="@container min-w-0">
          <CourtSmsCard />
        </div>
        <div className="@container min-w-0">
          <DocToolCard />
        </div>
        <div className="@container min-w-0">
          <DocParseCard />
        </div>
        <div className="@container min-w-0">
          <RenewalCard />
        </div>
      </div>
    </section>
  )
}
