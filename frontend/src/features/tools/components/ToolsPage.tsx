/**
 * 小工具页（`/tools`）：客户常用工具的集中入口。
 *
 * 首页不再堆四张快捷工具卡（平板上本来就拥挤），改为在这里分区呈现：
 * - 快捷工具：法院短信 / 文书转换 / 文档解析 / 续封申请书（原首页 ToolDock 整域搬来）；
 * - 企业信息查询：共享 `CompanyLookupPanel`（企查查 / 天眼查）；
 * - 身份证正反面合并：自动找边 + 临时图失败提示 + 归档到当事人；
 * - 利冲检查：`conflicts/check` + OA 扫码登录态失效处理。
 *
 * 宽屏两列（快捷工具占整行、其下三块两列 / 单列自适应），手机单列滚动。
 * 全部走后端既有接口，不改后端；企业信用报告（GSXT）由另一条线提供 REST API，
 * 本轮不接，卡内放一行说明。
 */

import { ShieldCheck, Wrench } from 'lucide-react'

import { PANEL } from '../ui'
import { CompanyLookupBlock } from './CompanyLookupBlock'
import { ConflictCheckBlock } from './ConflictCheckBlock'
import { IdentityMergeBlock } from './IdentityMergeBlock'
import { ToolDock } from './ToolDock'

export function ToolsPage() {
  return (
    <main className="app-page-enter @container mx-auto max-w-[1280px] px-6 pt-[26px] pb-20 min-[1280px]:px-8 max-[760px]:px-[14px] max-[760px]:pt-[18px]">
      <header className="mb-5">
        <div className="flex items-center gap-2.5">
          <span className="flex h-8 w-8 flex-none items-center justify-center rounded-card border border-border bg-card text-secondary-foreground">
            <Wrench className="h-4 w-4" aria-hidden />
          </span>
          <div className="min-w-0">
            <h1 className="text-display leading-[1.25] font-bold tracking-[-0.02em]">小工具</h1>
            <p className="mt-0.5 text-small text-muted-foreground">
              法院短信 · 文书转换 · 文档解析 · 续封申请书 · 查企业 · 身份证合并 · 利冲检查
            </p>
          </div>
        </div>
      </header>

      <div className="flex flex-col gap-5">
        {/* 快捷工具：原首页 ToolDock 四张卡（法院短信 / 文书转换 / 文档解析 / 续封申请书） */}
        <ToolDock />

        <div className="grid grid-cols-1 items-start gap-5 @min-[980px]:grid-cols-2">
          <CompanyLookupBlock />
          <IdentityMergeBlock />
          <div className="flex flex-col gap-5">
            <ConflictCheckBlock />
            <section className={`${PANEL} px-4 py-3`} aria-label="企业信用报告">
              <div className="flex items-center gap-2">
                <ShieldCheck className="size-3.5 flex-none text-muted-foreground" aria-hidden />
                <b className="text-body font-semibold">企业信用报告（GSXT）</b>
              </div>
              <p className="mt-1.5 text-meta leading-[1.6] text-muted-foreground">
                企业信用报告生成接口由后端后续提供，接入后在这里补上「生成 / 查看报告」入口；
                当前可先用上方「企业信息查询」看工商信息。
              </p>
            </section>
          </div>
        </div>
      </div>
    </main>
  )
}
