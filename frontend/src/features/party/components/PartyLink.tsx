/**
 * 当事人在业务页里的唯一点击入口。
 *
 * 三个落点（全局检索命中、项目编辑页当事人行、项目详情右栏）共用它：
 * 新窗口打开 360，避免带走当前页未保存的表单（项目编辑页的当事人区是
 * 「即时生效」的，同页其它字段却等「保存」）。
 */

import { clientDetail } from '@/app/paths'

export function PartyLink({
  id,
  name,
  className = '',
  newTab = true,
}: {
  id: number | null | undefined
  name: string
  className?: string
  newTab?: boolean
}) {
  const href = id == null ? undefined : clientDetail(id)
  const cls = `inline-flex items-center gap-1 border-b border-dashed border-muted-foreground/60 text-[13px] font-[550] hover:border-foreground ${className}`
  if (!href) return <span className={cls}>{name}</span>
  return (
    <a
      href={href}
      className={cls}
      target={newTab ? '_blank' : undefined}
      rel={newTab ? 'noreferrer' : undefined}
    >
      {name}
      <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" aria-hidden>
        <path d="M7 17 17 7M9 7h8v8" />
      </svg>
    </a>
  )
}
