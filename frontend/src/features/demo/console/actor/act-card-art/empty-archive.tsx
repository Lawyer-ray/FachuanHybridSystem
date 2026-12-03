/**
 * 过场卡插图：空着的档案盒 + 散落材料 + 清单上的空格
 *
 * 画的是**旧工具里的现场**，不是流程图。动效纪律见 `shared.tsx`（≤5s、跑完即静、reduce 全关）。
 */

import { BodyLines, Frame, GOLD, INK, MUTE, TINT } from './shared'

/* ────────────────── ⑤ 空着的档案盒 + 散落材料 + 清单上的空格 ────────────────── */

export function EmptyArchive(): React.ReactElement {
  const EDGE = '#d4d4d8'
  return (
    <Frame>
      {/* 散在桌上的材料：谁也不知道该归到哪一格 */}
      {[
        { x: 14, y: 26, r: -8 },
        { x: 60, y: 12, r: 4 },
        { x: 252, y: 20, r: 7 },
      ].map((sheet, index) => (
        <g
          key={sheet.x}
          className="fc-pop"
          style={{ animationDelay: `${index * 0.14}s` }}
          transform={`translate(${sheet.x} ${sheet.y}) rotate(${sheet.r})`}
        >
          <rect width="118" height="152" rx="3" fill="#ffffff" stroke={EDGE} />
          <BodyLines x={14} y={20} count={5} width={90} gap={13} tail={26} />
        </g>
      ))}

      {/* 档案盒：掀起来的盖子 + 正面 + 里面空着的槽位 */}
      <g className="fc-in" style={{ animationDelay: '0.4s' }} transform="translate(40 172)">
        <path d="M22 4 L306 4 L278 34 L50 34 Z" fill="#ffffff" stroke={EDGE} />
        <path d="M50 34 L278 34" stroke={EDGE} />
        <rect x="50" y="34" width="228" height="112" rx="4" fill="#ffffff" stroke={EDGE} />
        <rect x="62" y="46" width="204" height="88" rx="3" fill="#fafafa" />
        <rect x="62" y="46" width="62" height="88" rx="3" fill={TINT} />
        <rect x="72" y="108" width="42" height="5" rx="2.5" fill={MUTE} opacity="0.55" />
        <rect x="72" y="120" width="30" height="5" rx="2.5" fill={MUTE} opacity="0.4" />
        {/* 该放进去的那一册：先空着（虚线框自己画出来）→ 2.35s 淡出 → 实体册子换上来 */}
        <g className="fc-out" style={{ animationDelay: '2.35s' }}>
          <rect
            className="fc-draw"
            style={{ animationDelay: '0.95s' }}
            x="146"
            y="62"
            width="52"
            height="60"
            rx="3"
            fill="#ffffff"
            stroke={GOLD}
            strokeWidth="1.3"
            strokeDasharray="6 5"
            pathLength={1}
          />
          <path
            className="fc-fade"
            style={{ animationDelay: '1.2s' }}
            d="M156 78 L188 78 M156 90 L180 90 M156 102 L174 102"
            stroke={GOLD}
            strokeWidth="1.2"
            opacity="0.45"
          />
        </g>
        {/* 归位之后：书脊 + 标题条 + 页码，是「这一册放进去了」的样子 */}
        <g className="fc-swap" style={{ animationDelay: '2.5s' }}>
          <rect x="146" y="62" width="8" height="60" rx="2" fill={GOLD} opacity="0.7" />
          <rect x="154" y="62" width="44" height="60" rx="2" fill="#ffffff" stroke={GOLD} strokeWidth="1.2" />
          <rect x="160" y="72" width="30" height="4" rx="2" fill={GOLD} opacity="0.75" />
          <rect x="160" y="82" width="24" height="3.5" rx="1.75" fill={GOLD} opacity="0.35" />
          <rect x="160" y="90" width="27" height="3.5" rx="1.75" fill={GOLD} opacity="0.35" />
          <rect x="160" y="108" width="14" height="3" rx="1.5" fill={MUTE} opacity="0.6" />
        </g>
        <rect x="220" y="62" width="34" height="60" rx="3" fill="#ffffff" stroke={TINT} />
      </g>

      {/* 清单：两格已有，最后一格还是空的（缺的那一份） */}
      <g className="fc-in" style={{ animationDelay: '0.75s' }} transform="translate(286 172) rotate(2)">
        <rect width="102" height="146" rx="3" fill="#ffffff" stroke={EDGE} />
        <rect x="12" y="12" width="52" height="5" rx="2.5" fill={INK} opacity="0.7" />
        {[34, 62].map((y) => (
          <g key={y}>
            <path d={`M14 ${y} L32 ${y}`} stroke={EDGE} strokeWidth="1" />
            <rect x="42" y={y - 4} width="48" height="8" rx="3" fill={TINT} />
          </g>
        ))}
        <path d="M14 90 L32 90" stroke={GOLD} strokeWidth="1" strokeDasharray="4 4" />
        <rect
          className="fc-draw"
          style={{ animationDelay: '1.35s' }}
          x="42"
          y="86"
          width="48"
          height="8"
          rx="3"
          fill="#ffffff"
          stroke={GOLD}
          strokeDasharray="4 4"
          pathLength={1}
        />
        <path d="M12 120 L90 120" stroke={EDGE} />
        <path d="M12 130 L64 130" stroke={EDGE} opacity="0.6" />
      </g>
    </Frame>
  )
}
