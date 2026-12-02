/**
 * 演示速度三档旋钮（慢放 / 正常 / 快）。
 *
 * 从 `DemoCountdownOverlay` 拆出来：那个文件已经贴着 450 行硬红线，而旋钮是一块
 * 与倒计时逻辑无关的纯 UI（含它自己的键盘孤岛判据），拆开更清楚也更好测。
 * 现场只要回车推进演示，这个旋钮只影响动画时长。
 */
import { cn } from '@/lib/utils'

import { DEMO_PACE_FACTOR, DEMO_PACE_LABEL, setDemoPace } from './demo-mode'
import { DEMO_PACE_ORDER } from './demo-pace-keys'
import { useDemoPace } from './use-demo-pace'

/**
 * 「现场讲多快」的三档旋钮：慢放 / 正常 / 快，**只在演示栈**渲染。
 *
 * 为什么挂在这条悬浮条的 DOM 里而不是新开一层：演示栈上倒计时数字已经并进
 * `actor/ActsCapsule` 那条胶囊（见 `mergedIntoActor`），右下角那一簇就只剩胶囊本身；
 * 速度旋钮贴在胶囊正下方（胶囊 `bottom-16`，这里 `bottom-4`），视觉上仍是同一簇。
 *
 * 键盘：空格与 ←→ 是推进演示的全局快捷键（本文件的 window keydown、DemoCuebar 各有一条）。
 * 这组按钮必须是一块「键盘孤岛」：焦点在组内时把这三个键的冒泡截断，否则主持人按空格
 * 确认档位会顺手把演示推进一步；更糟的是全局那条还会 `preventDefault()`，把按钮自己的
 * 空格点击吃掉——现场表现为「档没切，反而前进了一幕」。本文件的空格监听另有
 * `isInsidePaceSwitch` 早退兜底；←→ 那条监听在 DemoCuebar 里，只能靠截断。
 */
export function DemoPaceSwitch() {
  const pace = useDemoPace()
  return (
    <div
      role="group"
      aria-label="演示速度"
      data-demo-pace-root="1"
      onKeyDown={(event) => {
        if (event.key === ' ' || event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
          event.stopPropagation()
        }
      }}
      className="inline-flex items-center gap-0.5 rounded-full border border-border bg-card/95 p-0.5 shadow-md backdrop-blur"
    >
      {DEMO_PACE_ORDER.map((option) => (
        <button
          key={option}
          type="button"
          onClick={() => setDemoPace(option)}
          aria-pressed={pace === option}
          aria-label={`演示速度：${DEMO_PACE_LABEL[option]}`}
          title={`演示速度 ${DEMO_PACE_LABEL[option]}（时长 ×${DEMO_PACE_FACTOR[option]}）`}
          className={cn(
            'rounded-full px-1.5 py-[3px] text-[10px] font-medium leading-none transition-colors duration-100',
            pace === option ? 'bg-foreground text-background' : 'text-muted-foreground hover:text-foreground',
          )}
        >
          {DEMO_PACE_LABEL[option]}
        </button>
      ))}
    </div>
  )
}
