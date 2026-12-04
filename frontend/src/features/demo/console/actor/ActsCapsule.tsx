/**
 * 右下角的小胶囊：**一颗 ▶ 按钮，播当前页面的内容**（速度恒为现场档，不提供三档切换）。
 *
 * 按钮原来印的是「下一幕 2/7」。主办方要的是「播我眼前这一页」，不是「接下来第几幕」：
 * 幕名与幕数归右边的幕次导航（点了才换页），胶囊里只留一颗播放键——台上也看不出
 * 这是个带编号的演示系统。具体演哪一幕在 `useActor.next()`：光标这一幕没演过就演它，
 * 演过了再按才顺下去一幕。
 *
 * 为什么不做成控制台/站表：主办方明确说「导航看起来太假」。所以这里只有一个胶囊，
 * **不列站表、不露讲稿**；台上看不出是演示系统，只看得出「点了下一步」。
 *
 * 原来胶囊上方还挂着一条提示（拍注 / 「演完（再按 ▶ 继续）」）：主办方 2026-12-06 说
 * 「播放演示的时候不需要这个说明文案」——它把讲稿进度摆到镜头前，已整条删掉。
 * 以后要加“提示”先想清楚：**这颗胶囊在台上只应该是一个播放键**。
 *
 * 速度：**台下不可调**。演示栈固定走「快速」（`getDemoPace()` 在演示栈上直接返回 fast，
 * 连 localStorage 都不看；动画里的 `pacedMs` 因此是 ×0.5——2026-12-04 由 ×1 调快），
 * 胶囊上不再摆 慢放/正常/快 三档——现场只有一簇控件，
 * 而一颗可以直接读懂的东西比三个要现场判断的按钮更可靠。
 *
 * 位置与层级：贴在 4:55 倒计时的上方（倒计时 bottom-4，高约 40px，两者错开 56px）。
 * z-index 必须比倒计时（`z-[110]`）、比预处理阅读器那层 `fixed z-[80]`、
 * **比幕前过场卡（`z-[140]`）与应用里的对话框（`z-[130]`）都高**——否则卡一亮，
 * 胶囊那颗 ▶ 就被盖住，"按 ▶ = 开始" 这条现场捷径就没了：
 * 实测第一次写成 `z-[65]` 时，胶囊在预处理页被阅读器整层盖住——DOM 在、坐标对、
 * `visibility: visible`，就是看不见（`elementFromPoint` 命中的是阅读器的 aside）。
 * 这种「存在但不可见」最难查，所以这里留一行把它钉死。
 *
 * 指针事件：**外壳 `pointer-events-none`，胶囊自己 `pointer-events-auto`**。
 * 原因不是审美：模态弹窗（Radix Dialog → dismissable-layer）开着时会把 `document.body`
 * 设成 `pointer-events: none`，只给弹窗内容那一层恢复 auto；胶囊是 body 的直接子节点 →
 * 整颗按钮被判成「点不动」，现场表现就是「▶ 按了没反应」。
 * 第 4 幕（法院短信）演完**故意不关**短信弹窗（见 `acts.ts` 的 court-sms 幕），
 * 主持人要靠这颗 ▶ 往下走，所以事件必须由胶囊自己接回来；外壳保持 none，
 * 胶囊旁边那点空白才不会挡住页面本身的点击。
 */

import { useEffect, useState } from 'react'

import { MousePointerClick, Play, RotateCcw, Timer } from 'lucide-react'

import { cn } from '@/lib/utils'

import { DEMO_COUNTDOWN_SECONDS, countdownState, resetTimer } from '../demo-mode'
import type { ActorPhase } from './useActor'

export interface ActsCapsuleProps {
  actNo: number
  total: number
  title: string
  phase: ActorPhase
  cursorHidden: boolean
  onNext: () => void
  onRestart: () => void
  onToggleCursor: () => void
}

export function ActsCapsule(props: ActsCapsuleProps) {
  const { actNo, total, title, phase, cursorHidden } = props
  // 倒计时并进同一条：演示栈上原来有两条悬浮控件（胶囊 + 倒计时条），
  // 视觉上很突兀。现在**全场只有这一处**画倒计时：原来的 DemoCountdownOverlay 已删
  // （它在非演示栈 5090 上也画一条，登录页上就挂着个 04:55，2026-12-05 按要求摘掉）。
  const [remaining, setRemaining] = useState(() => countdownState().remaining)
  useEffect(() => {
    const timer = window.setInterval(() => setRemaining(countdownState().remaining), 500)
    return () => window.clearInterval(timer)
  }, [])
  // 归零即停：`countdownState()` 已把负值钳成 0（见 demo-mode.ts），这里不再有「-00:35」的画法
  const mm = Math.floor(remaining / 60)
  const ss = remaining % 60
  const clock = `${String(mm).padStart(2, '0')}:${String(ss).padStart(2, '0')}`
  const running = phase === 'running'
  const playLabel = running ? `正在播放第 ${actNo}/${total} 幕` : '播放当前页面'

  return (
    <div className="pointer-events-none fixed bottom-14 right-3 z-[150]">
      <div className="pointer-events-auto flex items-center gap-0.5 rounded-[9px] border border-border bg-card/95 px-1 py-[3px] shadow-md backdrop-blur">
        <button
          type="button"
          onClick={props.onNext}
          // 稳定的机器钩子：aria-label 会随"播放中"变（屏幕阅读器要听到进度），
          // 彩排脚本/E2E 按名字抓会时中时不中，所以另给一个不变的 data-act。
          data-act="play"
          aria-label={playLabel}
          title={title ? `播放：${title}（快捷键 n）` : '播放当前页面（快捷键 n）'}
          className="grid size-[22px] place-items-center rounded-[6px] bg-foreground text-background transition-opacity hover:opacity-90"
        >
          <Play className="size-3" fill="currentColor" aria-hidden />
        </button>

        <span
          className={cn(
            'inline-flex items-center gap-1 px-1 font-mono text-[11px] font-semibold leading-4 tabular-nums',
            remaining <= 30 ? 'text-foreground' : 'text-muted-foreground',
          )}
          title={`剩余 ${clock}（总长 ${Math.floor(DEMO_COUNTDOWN_SECONDS / 60)}:${String(DEMO_COUNTDOWN_SECONDS % 60).padStart(2, '0')}）`}
        >
          <Timer className="size-3" aria-hidden />
          {clock}
        </span>

        <button
          type="button"
          onClick={props.onToggleCursor}
          className={cn(
            'inline-flex size-5 items-center justify-center rounded-[6px] hover:bg-secondary',
            cursorHidden ? 'text-muted-foreground/45' : 'text-muted-foreground',
          )}
          title={cursorHidden ? '显示演示光标' : '隐藏演示光标'}
          aria-label={cursorHidden ? '显示演示光标' : '隐藏演示光标'}
        >
          <MousePointerClick className="size-3" aria-hidden />
        </button>

        <button
          type="button"
          onClick={() => {
            // 计时退回「未开始」：再按 ▶ 才起表（一场重新开演不该带着上一场的剩余时间）
            resetTimer()
            props.onRestart()
          }}
          className="inline-flex size-5 items-center justify-center rounded-[6px] text-muted-foreground hover:bg-secondary hover:text-foreground"
          title="回到开场首页（重置计时与材料）"
          aria-label="重来"
        >
          <RotateCcw className="size-3" aria-hidden />
        </button>
      </div>
    </div>
  )
}
