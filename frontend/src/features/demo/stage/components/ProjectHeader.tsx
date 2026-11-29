import { UserPlus } from 'lucide-react'

import { StatusBadge } from '@/components/shared/StatusBadge'
import { cn } from '@/lib/utils'

import { DEMO_ACTORS, DEMO_TARGETS, type ActorId } from '../../types'

/**
 * 演示项目页的卡头：项目名 / 客户 / 服务期 / 团队头像组 + 「邀请泰方顾问」。
 *
 * 纯展示，不发请求：`peerOpen` 由页面状态给。按钮置灰而不是消失，是因为剧本
 * 第 4 幕真的会点它——点完要让观众看到「人已经进来了」，而不是点了没反应。
 * 水印 chip 与全页水印同一句口径：人名、公司名全部虚构。
 */
export function ProjectHeader({
  projectName,
  client,
  term,
  members,
  peerOpen,
  onInvitePeer,
}: {
  projectName: string
  client: string
  term: string
  /** 团队头像组，名字与颜色一律取 DEMO_ACTORS（演示里不虚构真实头像） */
  members: ActorId[]
  /** 泰方顾问是否已加入协作 */
  peerOpen: boolean
  onInvitePeer: () => void
}) {
  return (
    <header
      data-demo={DEMO_TARGETS.projectHeader}
      className="rounded-[12px] border border-border bg-card px-[18px] py-3.5 shadow-sm"
    >
      <div className="flex flex-wrap items-start gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <h1 className="min-w-0 truncate text-[15px] font-semibold tracking-[-0.01em]">{projectName}</h1>
            <StatusBadge tone="yellow">演示模式 · 样例数据</StatusBadge>
          </div>
          <div className="mt-1 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[12px] text-muted-foreground">
            <span className="truncate">{client}</span>
            <span aria-hidden className="text-border">
              ·
            </span>
            <span className="tabular-nums">服务期 {term}</span>
          </div>
        </div>

        <div className="flex flex-none items-center gap-3">
          <AvatarStack members={members} />
          <button
            type="button"
            data-demo={DEMO_TARGETS.invitePeer}
            onClick={onInvitePeer}
            disabled={peerOpen}
            className={cn(
              'inline-flex h-[31px] flex-none items-center gap-1.5 rounded-[8px] border px-[13px] text-[12.5px] font-semibold whitespace-nowrap transition-all',
              peerOpen
                ? 'cursor-not-allowed border-border bg-secondary/50 text-muted-foreground/55'
                : 'border-foreground bg-foreground text-background hover:opacity-85',
            )}
          >
            <UserPlus className="size-3.5" aria-hidden />
            {peerOpen ? '泰方顾问已加入' : '邀请泰方顾问'}
          </button>
        </div>
      </div>
    </header>
  )
}

/** 头像组：首字 + 语义色；后一个压住前一个的边，人数再多也不撑破卡头 */
function AvatarStack({ members }: { members: ActorId[] }) {
  return (
    <div className="flex items-center" role="group" aria-label="项目团队">
      {members.map((id, index) => {
        const actor = DEMO_ACTORS[id]
        return (
          <span
            key={id}
            title={`${actor.name} · ${actor.role}`}
            className={cn(
              'grid size-[26px] place-items-center rounded-full border-2 border-card text-[10.5px] font-semibold text-background',
              index > 0 && '-ml-2',
            )}
            style={{ backgroundColor: actor.color, zIndex: members.length - index }}
          >
            {actor.name.slice(0, 1)}
          </span>
        )
      })}
    </div>
  )
}
