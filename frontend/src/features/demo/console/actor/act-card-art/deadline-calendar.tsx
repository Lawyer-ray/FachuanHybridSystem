/**
 * 过场卡插图：日历上圈出来的到期日 + 压在下面的裁定
 *
 * 画的是**旧工具里的现场**，不是流程图。动效纪律见 `shared.tsx`（≤5s、跑完即静、reduce 全关）。
 */

import { BodyLines, Frame, GOLD, GOLD_TINT, INK, LINE, TINT } from './shared'

/* ─────────────────── ⑥ 日历上圈出来的到期日 + 压在下面的裁定 ─────────────────── */

export function DeadlineCalendar(): React.ReactElement {
  return (
    <Frame>
      {/* 压在日历下面的那份裁定：日期那一行被圈了起来 */}
      <g className="fc-in" style={{ animationDelay: '0.9s' }} transform="translate(150 176) rotate(6)">
        <rect width="196" height="170" rx="3" fill="#ffffff" stroke={LINE} />
        <BodyLines x={18} y={18} count={3} width={150} tail={44} />
        <rect x="62" y="86" width="112" height="5" rx="2.5" fill={GOLD_TINT} />
        <ellipse
          className="fc-draw"
          style={{ animationDelay: '1.45s' }}
          cx="118"
          cy="89"
          rx="62"
          ry="12"
          fill="none"
          stroke={GOLD}
          strokeWidth="1.5"
          pathLength={1}
        />
        <BodyLines x={18} y={112} count={3} width={150} gap={14} tail={52} />
      </g>

      {/* 日历：已经过去的日子涂灰，要命的那一天被手圈住 */}
      <g className="fc-in" transform="translate(18 16) rotate(-2)">
        <rect width="196" height="212" rx="4" fill="#ffffff" stroke={LINE} />
        <rect width="196" height="26" rx="4" fill={INK} />
        <rect x="14" y="10" width="42" height="5" rx="2.5" fill="#ffffff" opacity="0.8" />
        <rect x="152" y="9" width="30" height="7" rx="3.5" fill="#ffffff" opacity="0.35" />
        {Array.from({ length: 20 }, (_, index) => {
          const col = index % 5
          const row = Math.floor(index / 5)
          const past = index < 13
          return (
            <g
              key={index}
              className={past ? 'fc-fade' : undefined}
              style={past ? { animationDelay: `${0.25 + index * 0.045}s` } : undefined}
              transform={`translate(${12 + col * 36} ${38 + row * 34})`}
            >
              <rect width="28" height="26" rx="2" fill={past ? TINT : '#ffffff'} stroke={LINE} />
            </g>
          )
        })}
        {/* 手圈的那一格：到期日 */}
        <ellipse
          className="fc-draw"
          style={{ animationDelay: '1.2s' }}
          cx="152"
          cy="118"
          rx="21"
          ry="20"
          fill="none"
          stroke={GOLD}
          strokeWidth="1.8"
          pathLength={1}
        />
        <rect
          className="fc-fade"
          style={{ animationDelay: '1.05s' }}
          x="140"
          y="113"
          width="24"
          height="5"
          rx="2.5"
          fill={GOLD}
          opacity="0.75"
        />
      </g>

      {/* 笔：从日历上斜插出去，暗示「记在这里就完事了」 */}
      <g className="fc-in" style={{ animationDelay: '1.75s' }} transform="translate(96 246) rotate(-24)">
        <rect width="150" height="10" rx="5" fill="#ffffff" stroke={LINE} />
        <path d="M150 0 L172 5 L150 10 Z" fill={INK} />
        <rect x="20" y="0" width="10" height="10" fill={TINT} />
      </g>
    </Frame>
  )
}
