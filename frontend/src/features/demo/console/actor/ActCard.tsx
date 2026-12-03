/**
 * 幕前过场卡（title card）：一块全屏静止画面，讲完点一下散场，真页面已经在它背后加载好了。
 *
 * ## 为什么要有它
 *
 * 幕首 `goto` 之后是 `waitForSettled(12000)`：第一幕实测 5.2s 骨架屏、第五幕 2.8s、第二幕 2.6s。
 * 这 15~20 秒观众看的是别人家的白屏。过场卡把这段**换成**可讲的内容——
 * 它不增加时长，它是**替换**：卡存在的每一秒，本来也都在等页面。
 *
 * ## 为什么它不会被判成 PPT
 *
 * 卡上只有「一张旧工具的图 + 一句话 + 一对以前/现在」，**没有条目列表、也没有数字**；
 * 它不是内容载体，它是一扇门——点一下就消失，后面跟着的是真系统。PPT 是你**代替**产品讲，
 * 过场卡是产品**还没画完的那几秒**。
 *
 * ## 动效（2026-12-05 补）
 *
 * 1. **只有一次**入场分镜，总长约 3 秒：kicker → 标题 → 以前 → 现在 → 旁白依次上浮淡入
 *    （0 → 1.4s），接着插图那张歪纸**自己转正**（1.7 → 2.8s，`fc-straighten`）。放完就静止。
 *    为什么留这么长：卡要停 20 秒以上，1 秒半跑完的分镜回头就看不见了。
 *    **禁止循环动画**：这张卡要在投影上停 20 秒以上，任何 loop 都会变成干扰。
 * 2. **不用定时器**：全部是 CSS transition，靠 `shown` 这一个布尔驱动。卡依旧"零时长"。
 * 3. **`prefers-reduced-motion` 直接到终态**（`motion-reduce:transition-none` + `shown` 立即为真）。
 *
 * ## 四条硬约束（改这里之前先读）
 *
 * 1. **零时长**：卡片不自己前进、不排任何"自动消失"的定时器。站多久由主持人讲多久决定。
 *    唯一的定时器是散场那 200ms 淡出，而且带 cleanup。
 * 2. **四条路都能过**：点卡面任意处 / 右下角胶囊的 ▶ / 回车 / 空格 / ESC。现场最怕的是
 *    「我忘了怎么点，屏幕停在一张图上看不出怎么办」。
 * 3. **`onDismiss` 只发一次**：`firedRef` 上锁。actor 那边是 `await` 这个回调的，
 *    发两次会让剧本连着往下跑两拍。
 * 4. **不许挡住第一拍**：卡必须在剧本第一拍 `click` 之前卸载。`actor/dom.ts` 会把假光标
 *    飞到真按钮上，卡还在的话观众会看到光标飞向一个看不见的按钮——这种 bug 现场极难归因。
 *    (`useActor.ts` 里 `await showCard()` 之后再进 `for (const cue of act.cues)`，天然满足。)
 *
 * ## 层级（**这一层错过一次，第五幕当场穿帮**）
 *
 * `z-[140]`：必须**高于应用里的所有弹窗**（归档工作台 / 办理抽屉这类 Radix 对话框是 `z-[130]`，
 * 全屏遮罩也在这一层）。原来写成 `z-[120]`，第五幕实测：▶ 亮卡 → 卡背后开始加载归档页 →
 * 工作台自己弹出来（`z-[130]`）→ **把卡整块盖住**，观众看到的是工作台，主持人念的是卡上的话。
 *
 * 胶囊 `z-[150]` 比卡更高：卡在屏上时那颗 ▶ 仍然可点，按它就等于点卡面。
 * 幕次导航 `z-[129]` 在卡下面——卡亮着时不该还能跳去别的幕。
 *
 * ## 指针事件：根节点必须写 `pointer-events-auto`（2026-12-03 现场 bug）
 *
 * 现场反馈：「这一页鼠标一点就触发下载」。取证（Playwright 复现）：卡亮着的同时，
 * 卡背后的归档页把**归档工作台（Radix Dialog）**弹了出来，Radix 会给 `document.body`
 * 设 `pointer-events: none`（只给弹窗内容那一层恢复 `auto`）。`pointer-events` 是
 * **继承属性**，于是整张卡变成 `none`：卡看着在，`elementFromPoint` 却命中**它背后的工作台**——
 * 主持人那一下点击直接落到了工作台上。这次落到的是「下载完整卷宗」（浏览器当场下载 PDF），
 * 换个坐标就可能落到「确认归档」那种不可逆按钮上。
 *
 * 所以根节点显式写 `pointer-events-auto`（与胶囊 `ActsCapsule` 同一处理）：卡在屏上时
 * **所有点击都归卡**，背景一个都收不到。⚠️ 别删这个类，也别改成给外层加 `pointer-events-none`——
 * 问题不在卡自己算不算可点，而在它是 `body` 的后代，继承了别人的 `none`。
 *
 * ## 投影尺寸：整块舞台缩放，不留死白（2026-12-06 修）
 *
 * 旧版把内容行卡在 `max-w-[1160px]`，字号写死 42/19/15px，且整块**垂直居中**：
 * 投影（1920×1080 全屏）上表现为「中间一小团字 + 上下两大块白」，台下一排根本看不清
 * （用户原话：「留白太多了……我是要全屏展示的，台下观众可能看不到」）。
 *
 * 现在改成与静态开场页 `intro.html` 同一个做法：按一张 **1440×810 的设计稿**排版
 * （页头幕序 + 右上走法提示 / 中间标题 + 插图 / 页脚旁白 + 细线，三段撑满全高），再用
 * `scale(min(视口宽/1440, 视口高/810))` 整块缩放到视口。
 * - 投影 1920×1080 → ×1.33：标题 68px 画成 **91px**，「以前/现在」 29px 画成 39px、旁白 29px。
 *   1280×700 的笔记本 → ×0.87（标题 59px），仍比旧版的 42px 大。
 * - **改字号/间距只在 1440×810 这套数里改**，不要为了某个屏幕尺寸再加断点：
 *   缩放已经管掉了所有尺寸，再加 `sm:` / `lg:` 只会和缩放打架。
 * - 走法提示放**右上角**而不是页脚：右下角是 4:55 胶囊的地盘，1280×700 上实测被盖掉半句。
 */

import { useCallback, useEffect, useRef, useState } from 'react'

import { cn } from '@/lib/utils'

import { ActCardArt } from './ActCardArt'
import type { ActCardSpec } from './cards'

/** 散场淡出时长：够看出"它退场了"，又不让人觉得卡了一下 */
const LEAVE_MS = 200

/**
 * 设计稿尺寸（16:9）。**所有字号、间距都按这个坐标系写**，实际显示尺寸由下面的缩放决定。
 * 换比例要先想清楚：`intro.html` 的封面是 1280×720，这里是 1440×810，同一比例不同基准。
 */
const STAGE = { width: 1440, height: 810 } as const

/** 视口能装下这张设计稿的比例（取宽高两个方向里小的那个：宁可两侧/上下露白，也不裁切） */
function stageScale(): number {
  if (typeof window === 'undefined') return 1
  const width = window.innerWidth || STAGE.width
  const height = window.innerHeight || STAGE.height
  return Math.min(width / STAGE.width, height / STAGE.height)
}

/** 跟随视口变化的缩放系数（`resize` 已经覆盖了全屏切换 / 投屏改分辨率） */
function useStageScale(): number {
  const [scale, setScale] = useState(stageScale)
  useEffect(() => {
    const onResize = () => setScale(stageScale())
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])
  return scale
}

function prefersReducedMotion(): boolean {
  return typeof window.matchMedia === 'function' && window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

export interface ActCardProps {
  spec: ActCardSpec
  /** 卡散场（**只调用一次**）；actor 在这一刻才继续跑第一拍 */
  onDismiss: () => void
}

/** 入场分镜的时序（ms）。只影响"出现的那一下"，与卡停留多久无关 */
const REVEAL = { kicker: 0, art: 260, headline: 150, before: 350, after: 560, footnote: 760 } as const

/** 一块内容的上浮淡入：`shown` 一个布尔驱动，`delay` 决定它在分镜里的次序 */
function reveal(shown: boolean, delayMs: number): { className: string; style: React.CSSProperties } {
  return {
    className: cn(
      'transition-[opacity,transform] duration-[620ms] ease-out will-change-[opacity,transform]',
      'motion-reduce:transition-none',
      shown ? 'translate-y-0 opacity-100' : 'translate-y-[10px] opacity-0',
    ),
    style: { transitionDelay: shown ? `${delayMs}ms` : '0ms' },
  }
}

export function ActCard({ spec, onDismiss }: ActCardProps): React.ReactElement {
  // 入场淡入：挂载后下一帧把 opacity 推到 1（不用 keyframes，省一条 CSS 依赖）
  const [shown, setShown] = useState(false)
  const [leaving, setLeaving] = useState(false)
  const firedRef = useRef(false)
  // 整块舞台的缩放：卡是全屏投影用的，字号必须跟着屏幕走（见头注释「投影尺寸」）
  const scale = useStageScale()

  useEffect(() => {
    if (prefersReducedMotion() || typeof window.requestAnimationFrame !== 'function') {
      setShown(true)
      return
    }
    const id = window.requestAnimationFrame(() => setShown(true))
    return () => window.cancelAnimationFrame(id)
  }, [])

  const dismiss = useCallback(() => {
    if (firedRef.current) return
    firedRef.current = true
    setLeaving(true)
  }, [])

  // 淡出走定时器，**不依赖 transitionend**：动画被跳过（reduced-motion / 后台标签页）时
  // transitionend 可能永远不触发，那卡就永远不走、整幕卡死。
  useEffect(() => {
    if (!leaving) return
    const timer = window.setTimeout(onDismiss, prefersReducedMotion() ? 0 : LEAVE_MS)
    return () => window.clearTimeout(timer)
  }, [leaving, onDismiss])

  // 键盘兜底：回车 / 空格 / ESC 都能过
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Enter' && event.key !== ' ' && event.key !== 'Escape') return
      event.preventDefault()
      dismiss()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [dismiss])

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={`${spec.eyebrow}：${spec.headline}`}
      data-demo-act-card="1"
      onClick={dismiss}
      className={cn(
        // `pointer-events-auto` 不是可选项：Radix Dialog 打开时 body 被设成 none，
        // 卡会继承成「看得见、点不动、点击穿透」——见头注释「指针事件」。
        'pointer-events-auto fixed inset-0 z-[140] flex select-none items-center justify-center overflow-hidden bg-white',
        'text-[#18181b] transition-opacity duration-200 ease-out motion-reduce:transition-none',
        shown && !leaving ? 'opacity-100' : 'opacity-0',
      )}
    >
      {/* 1440×810 的设计稿：页头 / 正文 / 页脚三段撑满全高，再整块缩放到视口 */}
      <div
        className="relative flex shrink-0 flex-col px-[72px] py-[64px]"
        style={{
          width: STAGE.width,
          height: STAGE.height,
          transform: `scale(${scale})`,
          transformOrigin: 'center center',
        }}
      >
        {/*
          页头：左幕序、右走法提示。放在舞台顶边而不是跟着正文一起居中——居中就是旧版
          「上下两大块白」的根源；而提示放**右上角**是因为右下角被胶囊（▶ / 4:55 / ↻ / ✕）占着：
          1280×700 这类屏上，页脚那行提示正好被胶囊压住，实测盖得只剩半句。
        */}
        <div className="flex items-baseline justify-between gap-10">
          <div
            className={cn('flex items-center gap-3 font-mono text-[17px] tracking-[0.08em] text-[#b45309]', reveal(shown, REVEAL.kicker).className)}
            style={reveal(shown, REVEAL.kicker).style}
          >
            <span aria-hidden className="h-[2px] w-[34px] bg-[#b45309]" />
            {spec.eyebrow}
          </div>
          <span
            className={cn('shrink-0 font-mono text-[14px] tracking-[0.06em] text-[#a1a1aa]', reveal(shown, REVEAL.footnote).className)}
            style={reveal(shown, REVEAL.footnote).style}
          >
            {spec.hint}
          </span>
        </div>

        {/* 正文：左标题/对比，右插图。整块占满页头与页脚之间的空间并垂直居中 */}
        <div className="mt-12 flex min-h-0 flex-1 items-center gap-14">
          <div className="min-w-0 flex-1">
            {/* 一句话、第一人称；折行由数据里的 `\n` 决定（`whitespace-pre-line`），不吃浏览器排版 */}
            <h2
              // 68px 不是随手定的：左栅 840px ÷ (68 × 0.965) ≈ 12.8 → **一行最多 12 个汉字**。
              // 所以 cards.ts 里每行都控制在 12 字以内（第 2、6 幕恰好 12 字，已占满）。
              // 再大一点浏览器就会自己重新折行（实测被折成「……各 / 打一遍」），数据里写好的
              // `\n` 就白写了。要字更大：先加宽左栅（= 缩小插图），不要直接改字号。
              className={cn('whitespace-pre-line text-[68px] font-bold leading-[1.08] tracking-[-0.035em]', reveal(shown, REVEAL.headline).className)}
              style={reveal(shown, REVEAL.headline).style}
            >
              {spec.headline}
            </h2>

          {/*
            一苦一解，就两行：以前（灰、气得下来的那一步）→ 现在（实、紧接着动画要演的那一下）。
            **不是条目列表**——两条是一对因果，写第三条就变成 PPT 提纲了（见 cards.ts 铁律 1）。
            数字一个都不写：编一个好看的数字，评委问一句「怎么算的」就崩。
          */}
            <dl className="mt-10 space-y-5">
              <div className={cn('flex items-start gap-4', reveal(shown, REVEAL.before).className)} style={reveal(shown, REVEAL.before).style}>
                <span
                  aria-hidden
                  className="mt-[6px] grid size-[28px] shrink-0 place-items-center rounded-[7px] bg-[#f4f4f5] font-mono text-[15px] leading-none text-[#a1a1aa]"
                >
                  ✕
                </span>
                <div className="min-w-0">
                  <dt className="font-mono text-[14px] tracking-[0.14em] text-[#a1a1aa]">以前</dt>
                  <dd className="mt-1.5 text-[29px] leading-[1.38] text-[#52525b]">{spec.contrast.before}</dd>
                </div>
              </div>
              <div className={cn('flex items-start gap-4', reveal(shown, REVEAL.after).className)} style={reveal(shown, REVEAL.after).style}>
                <span
                  aria-hidden
                  className="mt-[6px] grid size-[28px] shrink-0 place-items-center rounded-[7px] bg-[#fef3c7] font-mono text-[15px] leading-none text-[#b45309]"
                >
                  ✓
                </span>
                <div className="min-w-0">
                  <dt className="font-mono text-[14px] tracking-[0.14em] text-[#b45309]">现在</dt>
                  <dd className="mt-1.5 text-[29px] font-medium leading-[1.38] text-[#18181b]">{spec.contrast.after}</dd>
                </div>
              </div>
            </dl>
          </div>

          {/* 插图占满这一栏的高度：它跟标题一起把“正文区”填满，不靠字号独个抬底气 */}
          <div
            className={cn('h-[480px] w-[430px] shrink-0 self-center', reveal(shown, REVEAL.art).className)}
            style={reveal(shown, REVEAL.art).style}
          >
            <ActCardArt art={spec.art} />
          </div>
        </div>

        {/*
          页脚：一行旁白。卡面上**不放按钮**：散场只靠右下角胶囊那颗 ▶（或点卡面任意处 /
          回车 / 空格 / ESC）——原来底部中间还摆一颗「开始」，台上同时出现两颗播放键，
          主持人每次都要想「该点哪个」。
          这条细线同时是舞台的下边界：三段（页头 / 正文 / 页脚）撑满 810 高，不再留一块死白。
        */}
        <div className="border-t border-[#e4e4e7] pt-7">
          {spec.footnote ? (
            <p
              className={cn('text-[22px] leading-[1.4] text-[#a1a1aa]', reveal(shown, REVEAL.footnote).className)}
              style={reveal(shown, REVEAL.footnote).style}
            >
              {spec.footnote}
            </p>
          ) : null}
        </div>
      </div>
    </div>
  )
}
