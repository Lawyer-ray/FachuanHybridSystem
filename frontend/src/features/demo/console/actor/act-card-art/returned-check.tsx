/**
 * 过场卡插图：盖章回传件：缺页空洞 / 签章偏出纸外 / 金额被圈住
 *
 * 画的是**旧工具里的现场**，不是流程图。动效纪律见 `shared.tsx`（≤5s、跑完即静、reduce 全关）。
 */

import { BodyLines, Frame, GOLD, GOLD_TINT, LINE } from './shared'

/* ─────────── ③ 盖章回传件：缺页空洞 / 签章偏出纸外 / 金额被红笔圈住 ─────────── */

export function ReturnedCheck(): React.ReactElement {
  return (
    <Frame>
      {/* 左：齐全的原件（内容填满，没有标记——对照组不说话） */}
      <g className="fc-in" transform="translate(10 26) rotate(-2)">
        <rect width="152" height="212" rx="3" fill="#ffffff" stroke={LINE} />
        <BodyLines x={16} y={24} count={4} width={120} />
        <BodyLines x={16} y={96} count={5} width={120} tail={34} />
        <BodyLines x={16} y={172} count={2} width={120} tail={52} />
      </g>

      {/* 右：客户回传的那一份，三处问题依次亮出来 */}
      <g className="fc-in" style={{ animationDelay: '0.25s' }} transform="translate(196 26) rotate(1.5)">
        <rect width="152" height="212" rx="3" fill="#ffffff" stroke={LINE} />

        <BodyLines x={16} y={24} count={2} width={120} />

        {/* 缺页：中间一段是空的虚线框（自己画出来） */}
        <rect
          className="fc-draw"
          style={{ animationDelay: '0.7s' }}
          x="14"
          y="58"
          width="124"
          height="42"
          rx="3"
          fill="#ffffff"
          stroke={GOLD}
          strokeWidth="1.3"
          strokeDasharray="6 5"
          pathLength={1}
        />
        <path
          className="fc-fade"
          style={{ animationDelay: '0.95s' }}
          d="M14 100 L138 58"
          stroke={GOLD}
          strokeWidth="1"
          strokeDasharray="3 4"
          opacity="0.5"
        />

        <BodyLines x={16} y={112} count={3} width={120} tail={30} />

        {/* 金额那一行被红笔圈住 */}
        <ellipse
          className="fc-draw"
          style={{ animationDelay: '1.15s' }}
          cx="74"
          cy="158"
          rx="52"
          ry="13"
          fill="none"
          stroke={GOLD}
          strokeWidth="1.6"
          opacity="0.9"
          pathLength={1}
        />
        <rect
          className="fc-fade"
          style={{ animationDelay: '1s' }}
          x={30}
          y={154}
          width="86"
          height="4.5"
          rx="2.25"
          fill={GOLD_TINT}
        />

        {/* 签章盖偏了：章压着纸边，一半在纸外 */}
        <g className="fc-pop" style={{ animationDelay: '1.4s' }} transform="translate(140 196)">
          <circle r="22" fill="none" stroke="#dc2626" strokeWidth="1.6" opacity="0.85" />
          <circle r="15" fill="none" stroke="#dc2626" strokeWidth="1" opacity="0.55" />
          <path d="M-15 0 L15 0 M0 -15 L0 15" stroke="#dc2626" strokeWidth="1" opacity="0.45" />
        </g>

        {/* 骑缝章的位置空着：装订边那条虚线 */}
        <path
          className="fc-draw"
          style={{ animationDelay: '1.65s' }}
          d="M152 8 L152 204"
          stroke={GOLD}
          strokeWidth="1.2"
          strokeDasharray="7 6"
          opacity="0.8"
          pathLength={1}
        />
      </g>
    </Frame>
  )
}
