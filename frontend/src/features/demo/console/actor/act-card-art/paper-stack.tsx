/**
 * 过场卡插图：一叠歪纸 + 转错方向的那张 + 扫描件文件名
 *
 * 画的是**旧工具里的现场**，不是流程图。动效纪律见 `shared.tsx`（≤5s、跑完即静、reduce 全关）。
 */

import { BodyLines, Frame, GOLD, GOLD_TINT, LINE, MUTE } from './shared'

/* ───────────────── ① 一叠歪纸 + 转错方向的那张 + 扫描件文件名 ───────────────── */

const SHEETS = [
  { x: 6, y: 92, r: -9 },
  { x: 18, y: 82, r: -6 },
  { x: 30, y: 74, r: -3 },
  { x: 42, y: 68, r: 1 },
  { x: 54, y: 64, r: 4 },
] as const

const FILE_NAMES = ['扫描件(1).pdf', '扫描件(2).pdf', '扫描件(3).pdf', '扫描件(4).pdf'] as const

/** 转正之后它们该叫什么 —— 卡上「改名」两个字的画面依据 */
const SEGMENT_NAMES = ['微信聊天记录', '增值税专用发票', '银行转账回单', '送货单'] as const

export function PaperStack(): React.ReactElement {
  return (
    <Frame>
      {/* 纸一张张落下来（后落的先到，像真的往桌上摞） */}
      {SHEETS.map((sheet, index) => (
        <g
          key={sheet.x}
          className="fc-pop"
          style={{ animationDelay: `${(SHEETS.length - index) * 0.09}s` }}
          transform={`translate(${sheet.x} ${sheet.y}) rotate(${sheet.r})`}
        >
          <rect width="150" height="200" rx="3" fill="#ffffff" stroke={LINE} />
          <BodyLines x={16} y={26} count={6} />
          {index > 1 ? <rect width="150" height="200" rx="3" fill="#fafafa" fillOpacity="0.55" /> : null}
        </g>
      ))}

      {/*
        转错方向的那一页：要被「旋正」的就是它，而且**它自己转**（`fc-straighten`，1.7s 起手）。
        外层 `transform` 只负责定位，内层用独立属性 `rotate` 做动画——两者不抢同一个属性
        （SVG 的 transform 表现属性会被 CSS transform 整体覆盖，写一起必错位）。
      */}
      <g className="fc-in" style={{ animationDelay: '0.55s' }} transform="translate(170 124)">
        <g className="fc-straighten">
          <rect width="150" height="200" rx="3" fill="#ffffff" stroke={GOLD} strokeWidth="1.4" strokeDasharray="7 5" />
          <BodyLines x={16} y={30} count={4} width={112} fill={GOLD_TINT} />
        </g>
      </g>

      {/* 旋转箭头：自己画出来（=「得人来转一下」） */}
      <g
        className="fc-draw"
        style={{ animationDelay: '1.05s' }}
        transform="translate(312 22) scale(1.75)"
        fill="none"
        stroke={GOLD}
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
        pathLength={1}
      >
        <path d="M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8" />
        <path d="M21 3v5h-5" />
      </g>

      <g transform="translate(4 330)">
        {/* 旧名字：出现（1.35s）→ 被划掉/淡出（2.95s）。两层 <g> 是因为同一个元素上
            两条 animation 会互相覆盖（animation 简写只有一个位置）。 */}
        <g className="fc-fade" style={{ animationDelay: '1.35s' }}>
          <g className="fc-out" style={{ animationDelay: '2.95s' }}>
            {FILE_NAMES.map((name, index) => (
              <text
                key={name}
                x="0"
                y={index * 14}
                fontSize="10.5"
                fill={MUTE}
                fontFamily="ui-monospace, Menlo, monospace"
                letterSpacing="0.02em"
              >
                {name}
              </text>
            ))}
          </g>
        </g>
        {/* 新名字：纸转正之后接着换上来（3.1s） */}
        <g className="fc-swap" style={{ animationDelay: '3.1s' }}>
          {SEGMENT_NAMES.map((name, index) => (
            <text
              key={name}
              x="0"
              y={index * 14}
              fontSize="10.5"
              fill={GOLD}
              fontFamily="ui-monospace, Menlo, monospace"
              letterSpacing="0.02em"
            >
              {name}
            </text>
          ))}
        </g>
      </g>
    </Frame>
  )
}
