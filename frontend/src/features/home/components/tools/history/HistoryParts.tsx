import { History } from 'lucide-react'

import { cn } from '@/lib/utils'

/**
 * 历史弹窗共用零件：三张工具卡（法院短信 / 文档解析 / 文书转换）的历史入口按钮、
 * 弹窗头部、分页底栏、状态徽章配色。文书转换是合并卡，历史按钮随卡头模式指向
 * 不同的弹窗（要素式 ⇄ DOC 转 DOCX）。
 */

/**
 * 历史列表的每页条数（后端分页契约，各卡的 listXxx(page) 都按它翻页）。
 *
 * 以前 4 个弹窗各写一份字面量 20（其中法院短信那份还是私有 PAGE_SIZE），
 * 后端改每页条数时总页数会与真实分页悄悄错位——表现为最后一页空白或翻不到。
 */
export const HISTORY_PAGE_SIZE = 20

/** 卡片头部的「历史」入口按钮（工具卡同款；合并卡随模式换 title） */
export function HistoryButton({ title, onClick }: { title: string; onClick: () => void }) {
  return (
    <button
      type="button"
      title={title}
      className="flex h-[26px] flex-none items-center gap-1 rounded-ctl border border-border bg-card px-2 text-micro font-medium text-secondary-foreground transition-colors hover:bg-secondary hover:text-foreground @max-[180px]:h-6 @max-[180px]:w-6 @max-[180px]:justify-center @max-[180px]:gap-0 @max-[180px]:px-0"
      onClick={onClick}
    >
      <History className="h-3 w-3 flex-none" />
      {/* 极窄卡（四列并排 ~160px）只留图标；文字用 sr-only 保留可访问名（按钮名仍是「历史」） */}
      <span className="@max-[180px]:sr-only">历史</span>
    </button>
  )
}

/** 分页底栏：上一页 / 页码 / 下一页 */
export function HistoryPager({
  page,
  totalPages,
  onChange,
}: {
  page: number
  totalPages: number
  onChange: (page: number) => void
}) {
  const btn =
    'rounded-ctl px-2.5 py-1 text-meta font-medium text-secondary-foreground transition-colors hover:bg-secondary hover:text-foreground disabled:cursor-not-allowed disabled:opacity-40'
  return (
    <div className="flex flex-none items-center justify-between border-t border-border px-4 py-2.5">
      <button type="button" className={btn} disabled={page <= 1} onClick={() => onChange(Math.max(1, page - 1))}>
        ← 上一页
      </button>
      <span className={cn('text-meta text-muted-foreground')}>
        第 {page} / {totalPages} 页
      </span>
      <button
        type="button"
        className={btn}
        disabled={page >= totalPages}
        onClick={() => onChange(Math.min(totalPages, page + 1))}
      >
        下一页 →
      </button>
    </div>
  )
}

/** 历史弹窗的头部（图标 + 标题 + 计数 + 右侧筛选区），与法院短信历史弹窗同款布局 */
export function HistoryHeader({
  title,
  count,
  children,
}: {
  title: string
  count: number
  children?: React.ReactNode
}) {
  return (
    <div className="flex flex-none items-center gap-2.5 border-b border-border px-4 py-3 pr-10">
      <b className="text-body font-semibold">{title}</b>
      <span className="text-meta text-muted-foreground">{count} 条</span>
      <span className="flex-1" />
      {children}
    </div>
  )
}
