/**
 * 过场卡插图：同一行当事人，在三张单据上各填一遍
 *
 * 画的是**旧工具里的现场**，不是流程图。动效纪律见 `shared.tsx`（≤5s、跑完即静、reduce 全关）。
 */

import { BodyLines, Frame, GOLD, GOLD_TINT, LINE, MUTE } from './shared'

/* ───────────── ② 同一行当事人，在三张单据上各填一遍（虚线把它们串起来） ───────────── */

const FORMS = [
  { x: 12, y: 26, r: -3 },
  { x: 128, y: 108, r: 0 },
  { x: 238, y: 190, r: 3 },
] as const

export function RepeatTyping(): React.ReactElement {
  return (
    <Frame>
      {/* 三张单据之间贴着右侧走的两段肘形虚线 */}
      {[
        { d: 'M176 96 L196 96 L196 148 L186 148', delay: '1.5s' },
        { d: 'M292 178 L312 178 L312 232 L300 232', delay: '1.75s' },
      ].map((elbow) => (
        <path
          key={elbow.d}
          className="fc-draw"
          style={{ animationDelay: elbow.delay }}
          d={elbow.d}
          fill="none"
          stroke={GOLD}
          strokeWidth="1.2"
          strokeDasharray="5 6"
          strokeLinecap="round"
          opacity="0.7"
        />
      ))}

      {FORMS.map((form, index) => (
        <g
          key={form.x}
          className="fc-in"
          style={{ animationDelay: `${index * 0.22}s` }}
          transform={`translate(${form.x} ${form.y}) rotate(${form.r})`}
        >
          <rect width="160" height="128" rx="4" fill="#ffffff" stroke={LINE} />
          <BodyLines x={14} y={16} count={2} width={92} gap={13} tail={18} />
          <rect x={14} y={46} width="132" height="1" fill={LINE} />
          {/* 当事人那一行：三张单上被填了三次 —— 这一格就是卡面的主角，
              每张上的那一行依次"敲"出来（scaleX 从 0 到 1 看着像落笔） */}
          <rect x={12} y={56} width="136" height="20" rx="3" fill={GOLD_TINT} />
          <g
            className="fc-fade"
            style={{
              animationDelay: `${0.45 + index * 0.45}s`,
              transformBox: 'fill-box',
              transformOrigin: 'left center',
            }}
          >
            <rect x={18} y={63} width="54" height="5" rx="2.5" fill={GOLD} opacity="0.75" />
            <rect x={78} y={61} width="1.6" height="10" fill={GOLD} />
          </g>
          <BodyLines x={14} y={86} count={3} width={118} gap={12} tail={40} />
        </g>
      ))}

      <g
        className="fc-draw"
        style={{ animationDelay: '1.95s' }}
        transform="translate(330 44)"
        pathLength={1}
        fill="none"
        stroke={MUTE}
        strokeWidth="1.8"
        strokeLinecap="round"
      >
        <path d="M30 4 A26 26 0 1 0 44 34" />
        <path d="M30 4 L18 10 M30 4 L16 -4" />
      </g>
    </Frame>
  )
}
