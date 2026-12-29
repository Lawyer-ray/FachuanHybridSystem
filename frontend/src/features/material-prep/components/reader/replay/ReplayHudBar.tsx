import { ChevronDown, Music, Pause, Play, RotateCcw, SlidersHorizontal, Video, Volume2, VolumeX, X } from 'lucide-react'
import type { ReplayBgmStyle, ReplayScript } from './replay-script'

const SPEED_OPTIONS = [
  { value: 0.5, label: '0.5× 沉浸' },
  { value: 0.8, label: '0.8×' },
  { value: 1.2, label: '1.2×' },
] as const

const BGM_OPTIONS: { value: ReplayBgmStyle; label: string }[] = [
  { value: 'off', label: '无配乐' },
  { value: 'cyber', label: '星际律动' },
  { value: 'workshop', label: '灵动工坊' },
]

/**
 * 导演播放器：默认隐藏（只留右下角极简唤醒胶囊，不遮挡页面），用户可随时手动展开。
 * 提供时间轴跳幕、暂停/重播、倍速、可选背景配乐（默认关闭）、镜头跟焦、音量推子与退出（Esc）。
 */
export function ReplayHudBar({
  open,
  onToggleOpen,
  script,
  progress,
  stepTitle,
  activeActIdx,
  paused,
  speed,
  bgmStyle,
  autoFollow,
  sfxOn,
  volumePct,
  onTogglePause,
  onRestart,
  onSeek,
  onSpeedChange,
  onBgmChange,
  onToggleFollow,
  onToggleSfx,
  onVolumeChange,
  onStop,
}: {
  open: boolean
  onToggleOpen: () => void
  script: ReplayScript
  progress: number
  stepTitle: string
  activeActIdx: number
  paused: boolean
  speed: number
  bgmStyle: ReplayBgmStyle
  autoFollow: boolean
  sfxOn: boolean
  volumePct: number
  onTogglePause: () => void
  onRestart: () => void
  onSeek: (t: number) => void
  onSpeedChange: (speed: number) => void
  onBgmChange: (style: ReplayBgmStyle) => void
  onToggleFollow: () => void
  onToggleSfx: () => void
  onVolumeChange: (pct: number) => void
  onStop: () => void
}) {
  const pct = Math.min(100, Math.round(progress * 100))

  if (!open) {
    return (
      <div className="mp-replay-hud-pill" data-testid="replay-hud-collapsed">
        <button
          type="button"
          onClick={onToggleOpen}
          className="inline-flex items-center gap-1.5 text-meta font-medium text-primary-foreground"
          title="展开推演播放器（倍速 / 背景配乐 / 进度条）"
        >
          <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden />
          <span>播放器</span>
          <span className="tabular-nums opacity-75">{pct}%</span>
        </button>
        <span className="h-3 w-px bg-card/25" aria-hidden />
        <button
          type="button"
          onClick={onStop}
          className="inline-flex items-center gap-1 text-meta text-primary-foreground/80 hover:text-primary-foreground"
          title="退出推演并恢复页面 (Esc)"
          aria-label="退出推演"
        >
          <X className="h-3.5 w-3.5" aria-hidden />
        </button>
      </div>
    )
  }

  const markers = [
    { label: '① 倒带自检', seek: 0.005, skipped: false },
    { label: `② ${script.engines.length}擎精扫`, seek: 0.13, skipped: false },
    { label: script.hasDisagreements ? '③ 分歧精校' : '③ 无分歧(跳过)', seek: 0.49, skipped: !script.hasDisagreements },
    {
      label: script.hasCuts ? `④ 拆${script.cutSteps.length + 1}段 & 溯源` : '④ 连贯确认 & 溯源',
      seek: script.hasDisagreements ? 0.73 : 0.69,
      skipped: false,
    },
  ]

  return (
    <div
      role="region"
      aria-label="识别推演播放器"
      data-testid="replay-hud-expanded"
      className="mp-replay-hud flex flex-col gap-2"
    >
      <div className="flex items-center gap-2">
        <span className="h-2 w-2 flex-none rounded-pill bg-status-green" aria-hidden />
        <span className="min-w-0 flex-1 truncate text-small font-semibold">{stepTitle}</span>
        <span className="flex-none text-meta tabular-nums opacity-80">{pct}%</span>
        <button
          type="button"
          onClick={onToggleOpen}
          className="inline-flex h-6 items-center gap-1 rounded-ctl px-1.5 text-meta opacity-80 hover:bg-card/15 hover:opacity-100"
          title="隐藏播放器"
        >
          <ChevronDown className="h-3.5 w-3.5" aria-hidden />
          <span>收起</span>
        </button>
      </div>

      {/* 进度条与四幕跳点 */}
      <div className="flex flex-col gap-1.5">
        <div
          role="slider"
          tabIndex={0}
          aria-label="推演进度"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={pct}
          onClick={(e) => {
            const rect = e.currentTarget.getBoundingClientRect()
            onSeek((e.clientX - rect.left) / Math.max(1, rect.width))
          }}
          onKeyDown={(e) => {
            if (e.key === 'ArrowRight') onSeek(Math.min(0.99, progress + 0.05))
            if (e.key === 'ArrowLeft') onSeek(Math.max(0, progress - 0.05))
          }}
          className="h-1.5 w-full cursor-pointer overflow-hidden rounded-pill bg-card/15"
        >
          <div className="mp-replay-track-fill" style={{ width: `${(progress * 100).toFixed(1)}%` }} />
        </div>

        <div className="grid grid-cols-4 gap-1">
          {markers.map((mk, idx) => (
            <button
              key={mk.label}
              type="button"
              disabled={mk.skipped}
              onClick={() => onSeek(mk.seek)}
              className={`rounded-tag border px-1.5 py-0.5 text-micro transition-colors ${
                mk.skipped
                  ? 'cursor-default border-border/15 opacity-35 line-through'
                  : activeActIdx === idx
                    ? 'border-status-purple bg-status-purple/30 font-semibold text-primary-foreground'
                    : 'border-border/20 bg-card/5 text-primary-foreground/75 hover:bg-card/15'
              }`}
            >
              {mk.label}
            </button>
          ))}
        </div>
      </div>

      {/* 播放、倍速、可选 BGM、跟焦、音量与退出 */}
      <div className="flex flex-wrap items-center gap-1.5">
        <button
          type="button"
          onClick={onTogglePause}
          className="inline-flex h-7 items-center gap-1 rounded-ctl border border-border/25 bg-card/10 px-2.5 text-meta hover:bg-card/20"
        >
          {paused ? <Play className="h-3 w-3" aria-hidden /> : <Pause className="h-3 w-3" aria-hidden />}
          <span>{paused ? '继续' : '暂停'}</span>
        </button>

        <button
          type="button"
          onClick={onRestart}
          className="inline-flex h-7 items-center gap-1 rounded-ctl border border-border/25 bg-card/10 px-2 text-meta hover:bg-card/20"
        >
          <RotateCcw className="h-3 w-3" aria-hidden />
          <span>重播</span>
        </button>

        <div className="inline-flex overflow-hidden rounded-ctl border border-border/25" role="group" aria-label="倍速">
          {SPEED_OPTIONS.map((opt) => (
            <button
              key={opt.value}
              type="button"
              onClick={() => onSpeedChange(opt.value)}
              className={`h-7 px-2 text-meta transition-colors ${
                speed === opt.value
                  ? 'bg-primary-foreground font-semibold text-foreground'
                  : 'text-primary-foreground/75 hover:bg-card/15'
              }`}
            >
              {opt.label}
            </button>
          ))}
        </div>

        <div
          className="inline-flex items-center overflow-hidden rounded-ctl border border-border/25"
          role="group"
          aria-label="背景配乐"
        >
          <span className="px-1.5 text-primary-foreground/70" aria-hidden>
            <Music className="h-3 w-3" />
          </span>
          {BGM_OPTIONS.map((opt) => (
            <button
              key={opt.value}
              type="button"
              onClick={() => onBgmChange(opt.value)}
              className={`h-7 px-2 text-meta transition-colors ${
                bgmStyle === opt.value
                  ? 'bg-primary-foreground font-semibold text-foreground'
                  : 'text-primary-foreground/75 hover:bg-card/15'
              }`}
            >
              {opt.label}
            </button>
          ))}
        </div>

        <button
          type="button"
          onClick={onToggleFollow}
          className={`inline-flex h-7 items-center gap-1 rounded-ctl border px-2 text-meta transition-colors ${
            autoFollow
              ? 'border-status-yellow bg-status-yellow/20 text-primary-foreground'
              : 'border-border/25 bg-card/10 text-primary-foreground/70'
          }`}
        >
          <Video className="h-3 w-3" aria-hidden />
          <span>跟焦</span>
        </button>

        <div className="inline-flex h-7 items-center gap-1.5 rounded-ctl border border-border/25 bg-card/10 px-2">
          <button
            type="button"
            onClick={onToggleSfx}
            aria-label={sfxOn ? '静音' : '开启声音'}
            className="inline-flex items-center gap-1 text-meta"
          >
            {sfxOn ? <Volume2 className="h-3.5 w-3.5" aria-hidden /> : <VolumeX className="h-3.5 w-3.5" aria-hidden />}
          </button>
          <input
            type="range"
            min={30}
            max={180}
            value={volumePct}
            aria-label="音效音量"
            onChange={(e) => onVolumeChange(Number(e.target.value))}
            className="h-1 w-14 cursor-pointer accent-status-yellow"
          />
        </div>

        <button
          type="button"
          onClick={onStop}
          className="ml-auto inline-flex h-7 items-center gap-1 rounded-ctl border border-status-red/50 bg-status-red/20 px-2.5 text-meta font-medium text-primary-foreground hover:bg-status-red/35"
        >
          退出 (Esc)
        </button>
      </div>
    </div>
  )
}
