/**
 * 过场卡插图：短信躺在手机里 + 手抄的案号 + 没改名的文书
 *
 * 画的是**旧工具里的现场**，不是流程图。动效纪律见 `shared.tsx`（≤5s、跑完即静、reduce 全关）。
 */

import { BodyLines, Frame, GOLD, GOLD_TINT, INK, LINE, MUTE, TINT } from './shared'

/* ───────────────── ④ 短信躺在手机里 + 手抄的案号 + 没改名的文书 ───────────────── */

export function SmsCopy(): React.ReactElement {
  return (
    <Frame>
      {/* 手机：两条短信，其中一条是法院来的（那条自己亮起来） */}
      <g className="fc-in" transform="translate(16 20)">
        <rect width="128" height="230" rx="14" fill="#ffffff" stroke={LINE} />
        <rect x="44" y="8" width="40" height="4" rx="2" fill={TINT} />
        <g transform="translate(10 26)">
          <rect width="92" height="40" rx="9" fill={TINT} />
          <BodyLines x={10} y={12} count={2} width={70} gap={12} tail={26} fill={LINE} />
        </g>
        <g className="fc-pop" style={{ animationDelay: '0.45s' }} transform="translate(26 82)">
          <rect width="92" height="56" rx="9" fill={GOLD_TINT} />
          <rect x={10} y={12} width={58} height={4.5} rx="2.25" fill={GOLD} opacity="0.8" />
          <BodyLines x={10} y={26} count={2} width={72} gap={12} tail={30} />
        </g>
        <BodyLines x={12} y={158} count={3} width={104} gap={13} tail={44} />
        <rect x="34" y="212" width="60" height="8" rx="4" fill={TINT} />
      </g>

      {/* 手抄的案号：划掉重写一遍（划的那一笔自己划过去） */}
      <g className="fc-in" style={{ animationDelay: '0.7s' }} transform="translate(178 34) rotate(-4)">
        <rect width="150" height="86" rx="4" fill="#ffffff" stroke={LINE} />
        <rect x="0" y="0" width="150" height="18" rx="4" fill={TINT} />
        <rect x="10" y="36" width="104" height="5" rx="2.5" fill="#d4d4d8" />
        <path
          className="fc-draw"
          style={{ animationDelay: '1.05s' }}
          d="M8 34 L118 44 M8 44 L118 34"
          stroke={MUTE}
          strokeWidth="1.3"
          strokeLinecap="round"
          pathLength={1}
        />
        <rect
          className="fc-fade"
          style={{ animationDelay: '1.35s' }}
          x="10"
          y="58"
          width="112"
          height="5"
          rx="2.5"
          fill={INK}
          opacity="0.75"
        />
        <path
          className="fc-draw"
          style={{ animationDelay: '1.55s' }}
          d="M130 52 L134 68 L138 52"
          fill="none"
          stroke={GOLD}
          strokeWidth="1.4"
          strokeLinecap="round"
          pathLength={1}
        />
      </g>

      {/* 摊在桌上的文书：文件名没改过，代理人得自己认 */}
      <g transform="translate(176 150)">
        {[
          { x: 0, y: 26, r: -6 },
          { x: 16, y: 14, r: -2 },
          { x: 32, y: 4, r: 2 },
        ].map((sheet, index) => (
          <g
            key={sheet.x}
            className="fc-pop"
            style={{ animationDelay: `${0.9 + index * 0.16}s` }}
            transform={`translate(${sheet.x} ${sheet.y}) rotate(${sheet.r})`}
          >
            <rect width="150" height="120" rx="3" fill="#ffffff" stroke={LINE} />
            <BodyLines x={14} y={18} count={5} width={116} gap={14} tail={30} />
          </g>
        ))}
        <g className="fc-fade" style={{ animationDelay: '1.55s' }} transform="translate(84 148)">
          <text fontSize="10.5" fill={MUTE} fontFamily="ui-monospace, Menlo, monospace">
            IMG_0847.pdf
          </text>
        </g>
      </g>

      <path
        className="fc-draw"
        style={{ animationDelay: '1.3s' }}
        d="M150 118 C 170 112 168 78 176 76"
        fill="none"
        stroke={GOLD}
        strokeWidth="1.2"
        strokeDasharray="4 5"
        strokeLinecap="round"
        opacity="0.7"
        pathLength={1}
      />
    </Frame>
  )
}
