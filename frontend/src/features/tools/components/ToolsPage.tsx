/**
 * 小工具页（`/tools`）：客户常用工具的集中入口。
 *
 * 首页不再堆四张快捷工具卡（平板上本来就拥挤），改为在这里分区呈现：
 * - 快捷工具：法院短信 / 文书转换 / 文档解析 / 续封申请书（原首页 ToolDock 整域搬来）；
 * - 企业信息查询：共享 `CompanyLookupPanel`（企查查 / 天眼查）；
 * - 身份证正反面合并：自动找边 + 临时图失败提示 + 归档到当事人；
 * - 利冲检查：`conflicts/check` + OA 扫码登录态失效处理；
 * - 企业信用报告（GSXT）：`client_gsxt_api` 任务列表 + 提交（选中当事人后拉取）；
 * - 快递查询（EMS/顺丰）：`express_query` 登录态 + 远程接管扫码 + 手动单号查询。
 *
 * 宽屏两列（快捷工具占整行、其下三块两列 / 单列自适应），手机单列滚动。
 */

import { Wrench } from 'lucide-react'

import { CompanyLookupBlock } from './CompanyLookupBlock'
import { ConflictCheckBlock } from './ConflictCheckBlock'
import { ExpressQueryBlock } from './ExpressQueryBlock'
import { GsxtReportBlock } from './GsxtReportBlock'
import { IdentityMergeBlock } from './IdentityMergeBlock'
import { LprInterestBlock } from './LprInterestBlock'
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
              法院短信 · 文书转换 · 文档解析 · 续封申请书 · LPR 利息计算器 · 查企业 · 身份证合并 · 利冲检查 · 快递查询
            </p>
          </div>
        </div>
      </header>

      <div className="flex flex-col gap-5">
        {/* 快捷工具：原首页 ToolDock 四张卡（法院短信 / 文书转换 / 文档解析 / 续封申请书） */}
        <ToolDock />

        {/* LPR 利息计算器：整行卡片（表单较宽） */}
        <LprInterestBlock />

        <div className="grid grid-cols-1 items-start gap-5 @min-[980px]:grid-cols-2">
          <CompanyLookupBlock />
          <IdentityMergeBlock />
          <div className="flex flex-col gap-5">
            <ConflictCheckBlock />
            <GsxtReportBlock />
            <ExpressQueryBlock />
          </div>
        </div>
      </div>
    </main>
  )
}
