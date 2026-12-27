/**
 * 演示空间首页：一张片单 + 一句「哪些是真的」。
 *
 * 不做环境探针的假绿灯：DS / BARLC 是否可达由页面在真正用到时判定（合同画布、
 * 核验卡），首页只说明演示数据的边界。
 */

import { Link } from 'react-router'

import { Play } from 'lucide-react'

import { demoCollabPath, ROUTES } from '@/app/paths'

export function DemoPage() {
  return (
    <div className="mx-auto min-h-[calc(var(--app-vh)*100)] max-w-[1080px] px-6 py-10">
      <div className="flex items-center gap-2">
        <div className="text-meta font-semibold tracking-[0.12em] text-muted-foreground">演示空间 · 样例数据</div>
        <Link to={ROUTES.home} className="ml-auto inline-flex items-center text-meta text-muted-foreground underline underline-offset-4 hover:text-foreground pointer-coarse:min-h-11 pointer-coarse:px-2">
          返回工作台
        </Link>
      </div>
      <h1 className="mt-2 text-hero font-semibold tracking-[-0.02em]">法穿 · 中泰跨境协作</h1>
      <p className="mt-2 max-w-[720px] text-body leading-[1.8] text-muted-foreground">
        把「客户法务上传 → AI 初审 → 律师复审 → 客户看到修订 → 确认定稿」整条链路演一遍。
        客户侧与律师侧的页面都复用真实前端组件；OnlyOffice 画布与 MCP 法条核验是真跑，
        项目名、人员、审查结果为虚构样例，<b className="text-foreground">不写入真实业务库</b>。
      </p>

      <div className="mt-8 grid gap-4 sm:grid-cols-2">
        <Link
          to={demoCollabPath()}
          className="group rounded-panel border border-border bg-card p-5 shadow-sm transition-colors hover:border-input"
        >
          <div className="flex items-center gap-2">
            <span className="grid size-8 place-items-center rounded-full bg-foreground text-background">
              <Play className="size-3.5" />
            </span>
            <div>
              <div className="text-body font-semibold">客户来稿 · AI 初审 · 律师复审</div>
              <div className="text-meta text-muted-foreground">9 幕 · 约 3 分钟</div>
            </div>
          </div>
          <ul className="mt-3 space-y-1 text-small text-muted-foreground">
            <li>· 客户上传页 / 顾问详情页 / 复审台，全部复用真实组件</li>
            <li>· 真 OnlyOffice 画布 + 真 MCP 法条核验（不可达时标离线）</li>
            <li>· 客户在同一链接看到律师修订，确认后定稿</li>
          </ul>
          <div className="mt-4 text-small font-semibold text-foreground group-hover:underline">开始 →</div>
        </Link>

        <div className="rounded-panel border border-dashed border-border bg-secondary/30 p-5">
          <div className="text-body font-semibold text-muted-foreground">更多场景</div>
          <p className="mt-2 text-small leading-[1.7] text-muted-foreground">
            银行批量诉讼、材料预处理的全流程演示按同一套引擎接入；当前版本只留这一条非诉线，先把链路跑通。
          </p>
        </div>
      </div>
    </div>
  )
}
