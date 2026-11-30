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
        <b className="text-[13.5px] font-semibold">快捷工具</b>
        <span className="text-[11px] text-muted-foreground">收案 · 文书 · 解析，不用进后台</span>
      </div>
      {/* 列数按本栏容器净宽（外层左栏 @container）。阈值按「卡片不窄于 ~300」定：
          四卡并排 1180、三卡 920、双栏 620（旧值 560 在恰好两栏时只剩 268 宽，
          合并卡卡头的模式切换器会被截成「DOC 转 DO…」）；再窄回落单栏。
          续封申请书排最后：它是一次性动作（传文书出稿），不像前三卡那样常驻待命。 */}
      <div className="grid grid-cols-1 gap-3 @min-[620px]:grid-cols-2 @min-[920px]:grid-cols-3 @min-[1180px]:grid-cols-4">
        <CourtSmsCard />
        <DocToolCard />
        <DocParseCard />
        <RenewalCard />
      </div>
    </section>
  )
}
