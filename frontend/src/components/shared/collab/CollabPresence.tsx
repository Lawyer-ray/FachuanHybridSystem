import { cn } from '@/lib/utils'
import type { CollabMember } from './types'

/**
 * 「谁正在看这份文件」头像条。
 *
 * 数据来自后端 `GET /doc-workspace/presence`（`services/presence.py` 的成员名单，
 * TTL 90s）：它是**展示信号**，不是权限，也不是「有几个人就有几条并发额度」的依据。
 *
 * 空数组**不渲染**：没人在看时不该在卡片头部留一块空气，也不该显示「0 人正在编辑」
 * 这种把「没人在」说成一种状态的文案。
 */

/** 头像直径（px）：22 与设计稿一致，卡片头部不会因为它被顶高。 */
const AVATAR_PX = 22
/** 叠放左移量：露出大半张脸，一眼数得出还有几个人。 */
const OVERLAP_PX = 6

/** 头像里的字：中文取姓，英文取首字母（`Somchai` → `S`），空名兜底 `?`。 */
function initial(name: string): string {
  const trimmed = name.trim()
  return trimmed ? trimmed.slice(0, 1).toUpperCase() : '?'
}

export function CollabPresence({
  members,
  meId,
  label = '正在编辑',
  max = 3,
  className,
}: {
  members: CollabMember[]
  /** 我是谁：只用来在自己那颗头像上标「（我）」，**不改顺序**（顺序是登记先后） */
  meId?: number | string
  /** 「N 人」后面那句话，默认「正在编辑」 */
  label?: string
  /** 最多叠几颗头像，其余折成 `+N` */
  max?: number
  className?: string
}) {
  if (members.length === 0) return null

  const shown = members.slice(0, Math.max(0, Math.floor(max)))
  const hidden = members.length - shown.length

  return (
    <div className={cn('flex min-w-0 items-center gap-1.5', className)}>
      <div className="flex flex-none items-center">
        {shown.map((member, index) => {
          const name = member.name.trim() || '未命名'
          const isMe = meId != null && String(member.id) === String(meId)
          return (
            <span
              key={member.id}
              title={`${name}${isMe ? '（我）' : ''}`}
              aria-label={`${name}${isMe ? '（我）' : ''}`}
              style={{
                width: AVATAR_PX,
                height: AVATAR_PX,
                marginLeft: index === 0 ? 0 : -OVERLAP_PX,
              }}
              className="grid flex-none place-items-center rounded-full bg-secondary text-[10px] font-semibold text-secondary-foreground ring-2 ring-white"
            >
              {initial(name)}
            </span>
          )
        })}
        {hidden > 0 && (
          <span
            style={{ width: AVATAR_PX, height: AVATAR_PX, marginLeft: -OVERLAP_PX }}
            className="grid flex-none place-items-center rounded-full bg-secondary text-[10px] font-semibold tabular-nums text-muted-foreground ring-2 ring-white"
          >
            +{hidden}
          </span>
        )}
      </div>
      <span className="flex min-w-0 items-center gap-1 text-[11px] whitespace-nowrap text-muted-foreground">
        <span className="size-1.5 flex-none rounded-full bg-status-green" />
        <span className="truncate">
          {members.length} 人{label}
        </span>
      </span>
    </div>
  )
}
