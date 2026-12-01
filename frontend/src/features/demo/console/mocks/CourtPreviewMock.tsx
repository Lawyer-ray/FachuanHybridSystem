/**
 * 外部系统 mock ②：人民法院在线服务「网上立案 · 申请预览」。
 *
 * ## 这个文件干什么
 * 一张蓝白政府站风的立案预览页：顶部标题栏 + 已填报字段（只读）+ 五个折叠区骨架
 * + 底部置灰的「提交」。字段全部来自 props，折叠区只给骨架。
 *
 * ## 边界在哪
 * - **纯展示**：不 fetch、不点提交、不 import 任何 `@/features` 模块。
 * - 底部按钮 `disabled`，旁边标红「系统不点」：代客点击提交是执业红线，
 *   演示里连一个能点的按钮都不留。
 * - 五个折叠区只画结构（灰条骨架），**不按 `fields` 编造表单**：`fields` 里没有分区归属，
 *   硬猜会把「被告住所地」塞进错的分区，观众一眼能看出是假的。
 * - 标题栏文字用 `text-status-blue-bg`（近白）而不是 `text-white`：颜色只走设计令牌。
 *
 * ## 为什么不那样做
 * - 不贴一张网真实截图：涉密且随版本漂移；画骨架只承诺「我们知道这一页长什么样」。
 * - 不用产品内卡片组件：政府站是方角、蓝底、宋体，产品里的圆角卡一出现就露馅。
 */

import { ChevronDown, Landmark } from 'lucide-react'

/** 一张网立案页的五个分区（顺序即页面顺序；真实系统也按这个顺序排） */
const COURT_SECTIONS = ['案件类型', '当事人', '诉讼请求', '证据材料', '送达地址']

interface CourtPreviewMockProps {
  /** 已填报字段（只读预览），如 案由 / 原告名称 / 诉讼请求金额 */
  fields: { label: string; value: string }[]
  /** 停住时的口径文案，如「已到预览页，未提交」 */
  stopNote: string
}

export function CourtPreviewMock({ fields, stopNote }: CourtPreviewMockProps) {
  return (
    <div className="overflow-hidden rounded-[4px] border border-border bg-card font-serif text-[12px] leading-[1.7] text-foreground">
      {/* 顶部标题栏 */}
      <div className="flex flex-wrap items-center gap-2 bg-status-blue px-3 py-2 text-status-blue-bg">
        <Landmark className="size-4 flex-none" aria-hidden />
        <span className="text-[13.5px] font-semibold">人民法院在线服务</span>
        <span className="text-[11.5px]">网上立案 · 申请预览</span>
        <span className="ml-auto rounded-[2px] border border-status-blue-bg px-1.5 text-[11px] font-semibold">
          演示页 · 未连接一张网
        </span>
      </div>

      <div className="flex flex-wrap items-center gap-2 border-b border-border bg-status-blue-bg px-3 py-1 text-[11px] text-status-blue">
        <span className="tabular-nums">已填报 {fields.length} 项</span>
        <span aria-hidden>·</span>
        <span>当前停在预览页，未提交</span>
        <span className="ml-auto text-muted-foreground">字段值全部来自演示素材</span>
      </div>

      <div className="px-3 py-2.5">
        {/* 已填报字段（只读） */}
        <div className="mb-1 flex items-baseline gap-1.5">
          <span className="font-semibold">已填报字段（只读）</span>
          <span className="text-[11px] tabular-nums text-muted-foreground">共 {fields.length} 项</span>
        </div>
        <dl className="grid grid-cols-1 gap-x-5 border border-border md:grid-cols-2">
          {fields.map((field) => (
            <div key={field.label} className="flex gap-2 border-b border-border px-2 py-1">
              <dt className="w-[86px] flex-none text-muted-foreground">{field.label}</dt>
              <dd className="min-w-0 flex-1 break-words">{field.value}</dd>
            </div>
          ))}
        </dl>

        {/* 五个折叠区骨架 */}
        <div className="mt-2.5 mb-1 flex items-baseline gap-1.5">
          <span className="font-semibold">表单分区（骨架）</span>
          <span className="text-[11px] text-muted-foreground">结构照真实页面，内容一律留白</span>
        </div>
        <div className="overflow-hidden rounded-[2px] border border-border">
          {COURT_SECTIONS.map((section, index) => (
            <details
              key={section}
              open={index === 0}
              className="group border-b border-border last:border-b-0"
            >
              <summary className="flex cursor-pointer list-none items-center gap-1.5 bg-secondary/60 px-2 py-1.5 font-semibold">
                <span className="flex size-4 flex-none items-center justify-center rounded-[1px] border border-border bg-card text-[10px] tabular-nums text-muted-foreground">
                  {index + 1}
                </span>
                {section}
                <ChevronDown
                  className="ml-auto size-3 flex-none text-muted-foreground transition-transform group-open:rotate-180"
                  aria-hidden
                />
              </summary>
              <div className="space-y-1.5 px-2 py-2">
                <div className="h-2.5 w-[62%] rounded-[1px] bg-secondary/60" />
                <div className="h-2.5 w-[84%] rounded-[1px] bg-secondary/60" />
                <div className="h-2.5 w-[45%] rounded-[1px] bg-secondary/60" />
                <p className="pt-0.5 text-[10.5px] text-muted-foreground">
                  此分区只画骨架，不伪造填写内容。
                </p>
              </div>
            </details>
          ))}
        </div>
      </div>

      {/* 底部：提交置灰 + 系统不点 */}
      <div className="flex flex-wrap items-center gap-2 border-t border-border bg-secondary/60 px-3 py-2">
        <button
          type="button"
          disabled
          className="flex h-[28px] flex-none cursor-not-allowed items-center rounded-[2px] border border-border bg-secondary/60 px-4 text-[12.5px] font-semibold text-muted-foreground"
        >
          提交
        </button>
        <span className="rounded-[2px] border border-border bg-status-red-bg px-1.5 text-[11px] font-semibold text-status-red">
          系统不点
        </span>
        <span className="min-w-0 flex-1 text-[11px] text-muted-foreground">{stopNote}</span>
      </div>
    </div>
  )
}
