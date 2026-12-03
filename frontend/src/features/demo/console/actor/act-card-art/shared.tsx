/**
 * 过场卡插图的共享件：调色板、动效样式表、两个绘图原语。
 *
 * ## 动效纪律（改这里之前先读）
 *
 * 1. **总时长 ≤ 5s、跑完停在终态**：`animation-fill-mode: both` + 无 `infinite`。目前最晚的
 *    一拍 1.7s 起、1.1s 结束（`fc-straighten`：那张歪纸自己转正，是整张卡的落点）。
 *    **卡不会因为动效晚散场**——散场永远由人决定。
 * 2. **不抢读字**：只有淡入 / 画线 / 轻微上移，没有闪烁、缩放弹跳、声音。一张卡可能被
 *    放着讲几十秒，跑完就静的图才耐看；循环动画看两遍就腻。
 * 3. **`prefers-reduced-motion: reduce` 全部关掉**，直接给终态（关掉动效不能关掉内容）。
 */

export const INK = '#18181b'
export const LINE = '#dcdce2'
export const TINT = '#eeeef1'
export const GOLD = '#b45309'
export const GOLD_TINT = '#fef3c7'
export const MUTE = '#a1a1aa'

/**
 * 动效样式表。放进 `<svg>` 里而不是全局 CSS：
 * 它只服务这六张图，扔进 `index.css` 只会让以后的人猜"这些 fc- 前缀是谁的"。
 */
const MOTION_CSS = `
  /* 用**独立变换属性**（translate / scale）而不是 transform —— 这一点是本文件最容易被改坏的地方：
     SVG 元素的定位靠的是 transform="translate(x y) rotate(r)" 这个**表现属性**，
     而 CSS 的 transform 会**整体覆盖**它。第一版写成 transform: translateY()，
     实测六张图全塌到左上角（两页纸叠成一张）。translate / scale 是独立属性，
     与定位用的 transform 叠加而不是覆盖。 */
  @keyframes fcIn { from { opacity: 0; translate: 0 9px } to { opacity: 1; translate: 0 0 } }
  @keyframes fcFade { from { opacity: 0 } to { opacity: 1 } }
  @keyframes fcPop { from { opacity: 0; scale: .94 } to { opacity: 1; scale: 1 } }
  @keyframes fcDraw { to { stroke-dashoffset: 0 } }
  /* 一条光带从左扫到右 = 机器在读这一叠纸（六张图都带，读的是「正在处理」这件事） */
  @keyframes fcSweep {
    0% { opacity: 0; translate: -140px 0 }
    12%, 86% { opacity: 1 }
    100% { opacity: 0; translate: 430px 0 }
  }
  /* 结论落定：勾自己画出来 */
  @keyframes fcTick { to { stroke-dashoffset: 0 } }
  /* 同一位置换文案：旧的先淡出，新的再淡入（「扫描件(1).pdf」变成「微信聊天记录」） */
  @keyframes fcOut { to { opacity: 0 } }
  @keyframes fcSwap { from { opacity: 0; translate: 0 4px } to { opacity: 1; translate: 0 0 } }
  /* 那页转错方向的纸**自己转正**——卡上「歪的自己就正了」的唯一画面依据。
     同样用独立属性 rotate（不是 transform），否则会把定位用的 transform 属性整个覆盖掉。 */
  @keyframes fcStraighten { from { rotate: -32deg } to { rotate: 0deg } }
  .fc-in { animation: fcIn .5s cubic-bezier(.22,.61,.36,1) both }
  .fc-fade { animation: fcFade .55s ease-out both }
  .fc-pop { animation: fcPop .45s cubic-bezier(.22,.61,.36,1) both; transform-box: fill-box; transform-origin: center }
  .fc-draw { stroke-dasharray: 1; stroke-dashoffset: 1; animation: fcDraw .85s ease-out both }
  .fc-straighten { animation: fcStraighten 1.1s cubic-bezier(.22,.61,.36,1) 1.7s both;
                   transform-box: fill-box; transform-origin: center }
  .fc-sweep { animation: fcSweep 1.5s cubic-bezier(.45,0,.25,1) 1.55s both }
  .fc-tick { stroke-dasharray: 1; stroke-dashoffset: 1; animation: fcTick .5s ease-out 2.75s both }
  .fc-out { animation: fcOut .35s ease-in both }
  .fc-swap { animation: fcSwap .5s cubic-bezier(.22,.61,.36,1) both }
  @media (prefers-reduced-motion: reduce) {
    .fc-in, .fc-fade, .fc-pop, .fc-draw, .fc-straighten, .fc-swap { animation: none !important;
      stroke-dashoffset: 0 !important; opacity: 1 !important; rotate: 0deg !important; translate: none !important }
    /* 光带与「换文案前的旧字」是**纯装饰**：关掉动效就直接不给看 */
    .fc-sweep, .fc-out { display: none !important }
  }
`

/** 一页纸上的正文行（行宽故意不齐，像真扫描件而不是排版样例） */
export function BodyLines({
  x,
  y,
  count,
  width = 118,
  gap = 15,
  fill = TINT,
  tail = 22,
}: {
  x: number
  y: number
  count: number
  width?: number
  gap?: number
  fill?: string
  tail?: number
}): React.ReactElement {
  return (
    <g>
      {Array.from({ length: count }, (_, line) => (
        <rect
          key={line}
          x={x}
          y={y + line * gap}
          width={line === count - 1 ? width - tail : width - (line % 3) * 14}
          height="4.5"
          rx="2.25"
          fill={fill}
        />
      ))}
    </g>
  )
}

/**
 * 横扫光带：一条金色光带从左掠过画面（1.55s 起手，1.5s 扫完）。
 *
 * 为什么放在 `Frame` 里而不是各图自己画：这六张讲的是同一件事——「机器在读这一叠东西」。
 * 放在画布层，六张图的节奏就自动一致，也不用在每张图里各抄一段。
 */
function ScanSweep(): React.ReactElement {
  return (
    <g className="fc-sweep" aria-hidden>
      <rect x="-30" y="0" width="34" height="380" fill={GOLD} opacity="0.07" />
      <rect x="-2" y="0" width="2.4" height="380" fill={GOLD} opacity="0.5" />
      <rect x="-30" y="0" width="34" height="380" fill="url(#fc-sweep-fade)" />
    </g>
  )
}

/** 落定勾：右下角自己画出来（2.75s 起手）——「这一步完事了」 */
function SettleTick(): React.ReactElement {
  return (
    <path
      className="fc-tick"
      d="M352 330 L360 339 L376 320"
      fill="none"
      stroke={GOLD}
      strokeWidth="2.2"
      strokeLinecap="round"
      strokeLinejoin="round"
      pathLength={1}
    />
  )
}

/**
 * 统一画布：尺寸、无障碍属性、以及每张图都要带的动效样式表。
 *
 * **尺寸由挂载它的那个盒子决定**（`h-full w-full`），图里不写死高度：
 * 过场卡按 1440×810 的设计稿排版并整块缩放到投影尺寸（见 `ActCard.tsx` 头注释），
 * 图写死 368px 会在投影上显得又小又空。`viewBox` 仍是 400×380，`meet` 默认居中，不变形。
 */
export function Frame({ children }: { children: React.ReactNode }): React.ReactElement {
  return (
    <svg
      viewBox="0 0 400 380"
      className="h-full w-full"
      preserveAspectRatio="xMidYMid meet"
      aria-hidden
      focusable="false"
      role="presentation"
    >
      <style>{MOTION_CSS}</style>
      <defs>
        <linearGradient id="fc-sweep-fade" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0%" stopColor="#ffffff" stopOpacity="0" />
          <stop offset="100%" stopColor="#ffffff" stopOpacity="0.9" />
        </linearGradient>
      </defs>
      {children}
      <ScanSweep />
      <SettleTick />
    </svg>
  )
}
