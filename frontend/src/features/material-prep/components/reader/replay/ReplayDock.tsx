import { SlidersHorizontal } from 'lucide-react'

export interface ReplayBotSlot {
  key: string
  callsign: string
  color: string
}

/**
 * 顶部动态机甲停机坪：按本包实际参与的 1~4 个引擎与工序动态渲染槽位。
 * 闲置机甲安静停泊，轮到哪道工序哪组才亮灯出列；右侧附带一键展开/收起隐藏播放器的开关。
 */
export function ReplayDock({
  stepTag,
  stepDesc,
  slots,
  activeKeys,
  bootedCount,
  hudOpen,
  onToggleHud,
}: {
  stepTag: string
  stepDesc: string
  slots: ReplayBotSlot[]
  activeKeys: readonly string[]
  bootedCount: number
  hudOpen: boolean
  onToggleHud: () => void
}) {
  const activeSet = new Set(activeKeys)

  return (
    <div className="mp-replay-dock-wrap" data-testid="replay-dock">
      <div className="mp-replay-dock">
        <div className="flex min-w-0 items-center gap-2">
          <span className="flex-none rounded-pill bg-status-blue px-2 py-0.5 text-micro font-bold text-primary-foreground">
            {stepTag}
          </span>
          <span className="truncate text-small font-medium">{stepDesc}</span>
        </div>

        <div className="flex flex-none items-center gap-1.5" data-replay-dock-slots>
          {slots.map((slot, idx) => (
            <div
              key={slot.key}
              data-dock-bot={slot.key}
              data-active={activeSet.has(slot.key) ? 'true' : 'false'}
              data-boot={activeKeys.length === 0 && idx < bootedCount ? 'true' : 'false'}
              className="mp-replay-slot text-micro"
            >
              <span
                className="h-2 w-2 flex-none rounded-pill"
                style={{ backgroundColor: slot.color }}
                aria-hidden
              />
              <span className="max-[960px]:hidden">{slot.callsign}</span>
            </div>
          ))}

          <button
            type="button"
            onClick={onToggleHud}
            title={hudOpen ? '收起导演播放器' : '手动打开导演播放器（调速 / 开启背景配乐 / 跳幕）'}
            aria-label={hudOpen ? '收起导演播放器' : '打开导演播放器'}
            className="ml-1 inline-flex h-6 items-center gap-1 rounded-ctl border border-border/30 bg-card/10 px-2 text-micro font-medium text-primary-foreground transition-colors hover:bg-card/20"
          >
            <SlidersHorizontal className="h-3 w-3" aria-hidden />
            <span>{hudOpen ? '隐藏控制' : '播放器'}</span>
          </button>
        </div>
      </div>
    </div>
  )
}
