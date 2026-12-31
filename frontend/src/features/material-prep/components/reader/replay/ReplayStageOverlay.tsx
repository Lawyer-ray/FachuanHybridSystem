import { useEffect, useRef } from 'react'
import type { ReplayBgmStyle, ReplayScript } from './replay-script'
import { ReplayDock, type ReplayBotSlot } from './ReplayDock'
import { ReplayHudBar } from './ReplayHudBar'
import './replay.css'

export interface ActiveBotTarget {
  key: string
  tx: number
  ty: number
  tether?: { x: number; y: number; color: string; dashed: boolean; width?: number }
  reticle?: { x: number; y: number; r: number; color: string }
}

export interface StageProjectile {
  sx: number
  sy: number
  cx: number
  cy: number
  tx: number
  ty: number
  p: number
  speed: number
  color: string
  label?: string
}

export interface StageShockwave {
  kind: 'ring' | 'slash'
  x?: number
  y?: number
  r?: number
  maxR?: number
  x1?: number
  y1?: number
  x2?: number
  y2?: number
  life: number
  color: string
}

export interface StageCalloutState {
  x: number
  y: number
  color: string
  tag: string
  body: string
}

export interface ReplayStageProps {
  script: ReplayScript
  slots: ReplayBotSlot[]
  progress: number
  stepTag: string
  stepDesc: string
  activeActIdx: number
  activeDockKeys: string[]
  bootedCount: number
  rewindTopRef: React.RefObject<number | null>
  callout: StageCalloutState | null
  showFinale: boolean
  hudOpen: boolean
  paused: boolean
  speed: number
  bgmStyle: ReplayBgmStyle
  autoFollow: boolean
  sfxOn: boolean
  volumePct: number
  /** 由导演 hook 在每帧写入最新目标与特效队列（ref 通道绕过 React 高频重渲染） */
  botTargetsRef: React.RefObject<Map<string, ActiveBotTarget>>
  projectilesRef: React.RefObject<StageProjectile[]>
  shockwavesRef: React.RefObject<StageShockwave[]>
  onToggleHud: () => void
  onTogglePause: () => void
  onRestart: () => void
  onSeek: (t: number) => void
  onSpeedChange: (speed: number) => void
  onBgmChange: (style: ReplayBgmStyle) => void
  onToggleFollow: () => void
  onToggleSfx: () => void
  onVolumeChange: (pct: number) => void
  onStop: () => void
}

function BotIconSvg({ slotKey, color }: { slotKey: string; color: string }) {
  const isBlade = slotKey === 'blade'
  const isEye = slotKey === 'paddleocr_vl'
  const isSpark = slotKey === 'spark'
  return (
    <svg viewBox="0 0 44 44" className="h-11 w-11" aria-hidden>
      <polygon points="22,6 35,14 33,30 22,36 11,30 9,14" fill="#18181b" stroke={color} strokeWidth={2.2} />
      <rect x={13} y={15} width={18} height={14} rx={5} fill={color} fillOpacity={0.3} />
      {isBlade ? (
        <path d="M16 17 L28 29 M28 17 L16 29" stroke="#ffffff" strokeWidth={2.4} strokeLinecap="round" />
      ) : isEye ? (
        <>
          <circle cx={22} cy={23} r={4.5} fill="#ffffff" />
          <circle cx={22} cy={23} r={2} fill={color} />
        </>
      ) : isSpark ? (
        <path d="M23 15 L18 23 H23 L21 31 L27 22 H22 Z" fill="#ffffff" />
      ) : (
        <rect x={16} y={20} width={12} height={5} rx={2.5} fill="#ffffff" />
      )}
    </svg>
  )
}

/**
 * 60fps Canvas 激光/数据光珠/刀光 + 过阻尼急停机甲层 + 顶部停机坪 + 默认隐藏的导演播放器。
 * 所有高频位移通过 ref + CSS transform3d 驱动，不触发 React 重渲染。
 */
export function ReplayStageOverlay(props: ReplayStageProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const rewindDomRef = useRef<HTMLDivElement | null>(null)
  const botDomRefs = useRef<Map<string, HTMLDivElement>>(new Map())
  const botPosRef = useRef<Map<string, { x: number; y: number }>>(new Map())
  const pausedRef = useRef(props.paused)
  useEffect(() => {
    pausedRef.current = props.paused
  }, [props.paused])

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return
    const ctx = canvas.getContext('2d')
    if (!ctx) return

    const resize = () => {
      const dpr = Math.min(window.devicePixelRatio || 1, 2)
      canvas.width = Math.floor(window.innerWidth * dpr)
      canvas.height = Math.floor(window.innerHeight * dpr)
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    }
    resize()
    window.addEventListener('resize', resize)

    let rafId = 0
    const draw = (now: number) => {
      ctx.clearRect(0, 0, window.innerWidth, window.innerHeight)

      const rewindEl = rewindDomRef.current
      if (rewindEl) {
        const ry = props.rewindTopRef.current
        if (ry == null) {
          rewindEl.style.display = 'none'
        } else {
          rewindEl.style.display = 'flex'
          rewindEl.style.transform = `translate3d(0, ${ry.toFixed(1)}px, 0)`
        }
      }

      const targets = props.botTargetsRef.current
      for (const slot of props.slots) {
        const target = targets.get(slot.key)
        const dockEl = document.querySelector(`[data-dock-bot="${slot.key}"]`)
        const dockRect = dockEl?.getBoundingClientRect()
        const restX = dockRect ? dockRect.left + dockRect.width * 0.5 : window.innerWidth * 0.5
        const restY = dockRect ? dockRect.top + dockRect.height * 0.5 : 74

        const cur = botPosRef.current.get(slot.key) ?? { x: restX, y: restY }
        const tx = target ? target.tx : restX
        const ty = target ? target.ty : restY
        cur.x += (tx - cur.x) * 0.18
        cur.y += (ty - cur.y) * 0.18
        botPosRef.current.set(slot.key, cur)

        const dom = botDomRefs.current.get(slot.key)
        if (dom) {
          dom.style.opacity = target ? '1' : '0'
          dom.style.transform = `translate3d(${cur.x.toFixed(1)}px, ${cur.y.toFixed(1)}px, 0)`
        }

        if (target?.tether) {
          const t = target.tether
          ctx.save()
          ctx.beginPath()
          if (t.dashed) ctx.setLineDash([7, 5])
          ctx.moveTo(cur.x, cur.y + 8)
          ctx.lineTo(t.x, t.y)
          ctx.strokeStyle = t.color
          ctx.lineWidth = t.width ?? 2.2
          ctx.globalAlpha = 0.88
          ctx.shadowColor = t.color
          ctx.shadowBlur = 8
          ctx.stroke()
          ctx.beginPath()
          ctx.setLineDash([])
          ctx.arc(t.x, t.y, 4, 0, Math.PI * 2)
          ctx.fillStyle = t.color
          ctx.fill()
          ctx.restore()
        }

        if (target?.reticle) {
          const ret = target.reticle
          ctx.save()
          ctx.translate(ret.x, ret.y)
          ctx.rotate(now * 0.0025)
          ctx.strokeStyle = ret.color
          ctx.lineWidth = 1.8
          ctx.setLineDash([8, 5])
          ctx.beginPath()
          ctx.arc(0, 0, ret.r, 0, Math.PI * 2)
          ctx.stroke()
          ctx.restore()
        }
      }

      const projectiles = props.projectilesRef.current
      for (let i = projectiles.length - 1; i >= 0; i--) {
        const pr = projectiles[i]!
        pr.p += pr.speed * (pausedRef.current ? 0.2 : 1)
        if (pr.p >= 1) {
          projectiles.splice(i, 1)
          continue
        }
        const u = 1 - pr.p
        const x = u * u * pr.sx + 2 * u * pr.p * pr.cx + pr.p * pr.p * pr.tx
        const y = u * u * pr.sy + 2 * u * pr.p * pr.cy + pr.p * pr.p * pr.ty
        ctx.save()
        ctx.beginPath()
        ctx.arc(x, y, 3.8, 0, Math.PI * 2)
        ctx.fillStyle = pr.color
        ctx.shadowColor = pr.color
        ctx.shadowBlur = 9
        ctx.fill()
        if (pr.label) {
          ctx.font = '700 10.5px -apple-system, sans-serif'
          ctx.fillStyle = pr.color
          ctx.fillText(pr.label, x + 6, y - 4)
        }
        ctx.restore()
      }

      const waves = props.shockwavesRef.current
      for (let i = waves.length - 1; i >= 0; i--) {
        const sw = waves[i]!
        sw.life -= 0.036
        if (sw.life <= 0) {
          waves.splice(i, 1)
          continue
        }
        ctx.save()
        ctx.globalAlpha = sw.life
        ctx.strokeStyle = sw.color
        if (sw.kind === 'ring' && sw.x != null && sw.y != null && sw.r != null && sw.maxR != null) {
          sw.r += (sw.maxR - sw.r) * 0.16
          ctx.lineWidth = 2.2 * sw.life
          ctx.beginPath()
          ctx.arc(sw.x, sw.y, sw.r, 0, Math.PI * 2)
          ctx.stroke()
        } else if (sw.x1 != null && sw.y1 != null && sw.x2 != null && sw.y2 != null) {
          ctx.lineWidth = 4.5 * sw.life
          ctx.shadowColor = sw.color
          ctx.shadowBlur = 14
          ctx.beginPath()
          ctx.moveTo(sw.x1, sw.y1)
          ctx.lineTo(sw.x2, sw.y2)
          ctx.stroke()
        }
        ctx.restore()
      }

      rafId = window.requestAnimationFrame(draw)
    }

    rafId = window.requestAnimationFrame(draw)
    return () => {
      window.cancelAnimationFrame(rafId)
      window.removeEventListener('resize', resize)
    }
  }, [props.slots, props.botTargetsRef, props.projectilesRef, props.shockwavesRef, props.rewindTopRef])

  return (
    <div className="mp-replay-root" data-testid="replay-stage-overlay">
      <ReplayDock
        stepTag={props.stepTag}
        stepDesc={props.stepDesc}
        slots={props.slots}
        activeKeys={props.activeDockKeys}
        bootedCount={props.bootedCount}
        hudOpen={props.hudOpen}
        onToggleHud={props.onToggleHud}
      />

      <div ref={rewindDomRef} className="mp-replay-rewind" style={{ top: 0, display: 'none' }}>
        <span className="mp-replay-rewind-tag text-micro">
          ↺ REWINDING TO INITIAL STATE · 恢复未分段初始状态
        </span>
      </div>

      <canvas ref={canvasRef} className="mp-replay-canvas" aria-hidden />

      {props.slots.map((slot) => (
        <div
          key={slot.key}
          ref={(node) => {
            if (node) botDomRefs.current.set(slot.key, node)
            else botDomRefs.current.delete(slot.key)
          }}
          className="mp-replay-bot"
          style={{ opacity: 0, ['--bot-color' as string]: slot.color }}
        >
          <div className="relative grid h-full w-full place-items-center">
            <div className="mp-replay-bot-halo" />
            <BotIconSvg slotKey={slot.key} color={slot.color} />
            <span className="mp-replay-bot-callsign text-micro">{slot.callsign}</span>
          </div>
        </div>
      ))}

      {props.callout && (
        <div
          className="mp-replay-callout text-meta"
          style={{
            left: `${props.callout.x.toFixed(1)}px`,
            top: `${props.callout.y.toFixed(1)}px`,
            ['--callout-color' as string]: props.callout.color,
          }}
        >
          <div className="text-micro font-bold" style={{ color: props.callout.color }}>
            {props.callout.tag}
          </div>
          <div className="font-medium">{props.callout.body}</div>
        </div>
      )}

      {props.showFinale && (
        <div className="mp-replay-finale">
          <div className="text-micro font-bold opacity-75">RECOGNITION PIPELINE COMPLETE</div>
          <div className="mt-1 text-title font-bold">
            {props.script.totalPages} 页材料 ➔ {props.script.cutSteps.length + 1} 份归档材料已就位
          </div>
          <div className="mt-2 flex items-center justify-center gap-2 text-small opacity-85">
            <span>{props.script.engines.length} 引擎协同</span>
            <span>·</span>
            <span>{props.script.totalChars} 字正文</span>
            {props.script.totalDisagreements > 0 && (
              <>
                <span>·</span>
                <span>{props.script.totalDisagreements} 处分歧锁定</span>
              </>
            )}
          </div>
        </div>
      )}

      <ReplayHudBar
        open={props.hudOpen}
        onToggleOpen={props.onToggleHud}
        script={props.script}
        progress={props.progress}
        stepTitle={`${props.stepTag} · ${props.stepDesc}`}
        activeActIdx={props.activeActIdx}
        paused={props.paused}
        speed={props.speed}
        bgmStyle={props.bgmStyle}
        autoFollow={props.autoFollow}
        sfxOn={props.sfxOn}
        volumePct={props.volumePct}
        onTogglePause={props.onTogglePause}
        onRestart={props.onRestart}
        onSeek={props.onSeek}
        onSpeedChange={props.onSpeedChange}
        onBgmChange={props.onBgmChange}
        onToggleFollow={props.onToggleFollow}
        onToggleSfx={props.onToggleSfx}
        onVolumeChange={props.onVolumeChange}
        onStop={props.onStop}
      />
    </div>
  )
}
