import { useCallback, useEffect, useRef, type PointerEvent } from 'react'

import { useMediaQuery } from '@/hooks/use-media'
import { cn } from '@/lib/utils'
import './squirrel-pet.css'

/**
 * 九格精灵图的尾巴帧只能整格跳。CSS transition 和 WAAPI 都不行：
 * WebKit 会把 <integer> 自定义属性按小数插值，Chrome 的 steps() transition
 * 中途反向也会从半格开始插值——两者都会把尾巴画成两帧残片。
 * 所以这里用 rAF 直接写整数帧序号，每帧恰好过去一个步长。
 */
const TAIL_FRAMES = 8
const TAIL_OPEN_MS = 360
const TAIL_CLOSE_MS = 520
const TOUCH_OPEN_MS = 312
const TOUCH_CLOSE_MS = 468

/** 只响应图标内的指针；不监听整个页面，不接管外层链接的点击、焦点或键盘。 */
export function SquirrelPet({ size, className }: { size: number; className?: string }) {
  const live = useMediaQuery('(prefers-reduced-motion: no-preference)')
  const sprite = useRef<HTMLSpanElement>(null)
  const tailFrame = useRef(0)
  const tailTarget = useRef(0)
  const tailRaf = useRef<number | null>(null)

  const paintTail = useCallback((frame: number) => {
    tailFrame.current = frame
    const tail = sprite.current?.querySelector<HTMLElement>('.fc-pet__tail')
    if (tail) tail.style.backgroundPositionY = `${frame * 12.5}%`
  }, [])

  const stopTail = useCallback(() => {
    if (tailRaf.current != null) {
      cancelAnimationFrame(tailRaf.current)
      tailRaf.current = null
    }
  }, [])

  const animateTail = useCallback(
    (target: number, duration: number, onDone?: () => void) => {
      if (tailRaf.current != null && tailTarget.current === target) return
      stopTail()
      tailTarget.current = target
      const start = tailFrame.current
      if (start === target) {
        onDone?.()
        return
      }
      const count = Math.abs(target - start)
      // 一个步长固定占整段时长的 1/8；半途反向也只走剩下的整格，不会变速。
      const stepMs = duration / TAIL_FRAMES
      const direction = target > start ? 1 : -1
      let startedAt: number | null = null
      const tick = (now: number) => {
        // 用 rAF 自己的时间戳起算：测试的 fake timers 不会同步 performance.now()。
        startedAt ??= now
        const step = Math.min(count, Math.floor((now - startedAt) / stepMs))
        paintTail(start + direction * step)
        if (step >= count) {
          tailRaf.current = null
          onDone?.()
          return
        }
        tailRaf.current = requestAnimationFrame(tick)
      }
      tailRaf.current = requestAnimationFrame(tick)
    },
    [paintTail, stopTail],
  )

  useEffect(() => {
    // 键盘聚焦外层链接时也展开尾巴（头部与眼睛的样式由 CSS :focus-visible 控制）。
    const pet = sprite.current
    const anchor = pet?.closest('a')
    if (!pet || !anchor) return undefined
    const onFocus = () => {
      if (anchor.matches(':focus-visible')) animateTail(TAIL_FRAMES, TAIL_OPEN_MS)
    }
    const onBlur = () => {
      if (!pet.hasAttribute('data-curious')) animateTail(0, TAIL_CLOSE_MS)
    }
    anchor.addEventListener('focus', onFocus)
    anchor.addEventListener('blur', onBlur)
    return () => {
      anchor.removeEventListener('focus', onFocus)
      anchor.removeEventListener('blur', onBlur)
      stopTail()
    }
  }, [animateTail, stopTail])

  function look(event: PointerEvent<HTMLSpanElement>) {
    const pet = sprite.current
    if (!pet || event.pointerType === 'touch') return
    const rect = event.currentTarget.getBoundingClientRect()
    const x = (event.clientX - rect.left) / size - 0.5
    const y = (event.clientY - rect.top) / size - 0.5
    pet.style.setProperty('--pet-tilt', `${x * 15}deg`)
    pet.style.setProperty('--pet-x', `${x * 6}%`)
    pet.style.setProperty('--pet-y', `${y * 5}%`)
    pet.dataset.curious = ''
    animateTail(TAIL_FRAMES, TAIL_OPEN_MS)
  }

  function relax() {
    if (sprite.current) delete sprite.current.dataset.curious
    animateTail(0, TAIL_CLOSE_MS)
  }

  function hop(event: PointerEvent<HTMLSpanElement>) {
    const pet = sprite.current
    if (!pet || event.button !== 0) return
    // 触屏没有悬停，单次展开再收卷。动画结束不留 hover 状态，也不延迟外层导航。
    if (event.pointerType === 'touch') {
      animateTail(TAIL_FRAMES, TOUCH_OPEN_MS, () => animateTail(0, TOUCH_CLOSE_MS))
    }
    pet.animate?.([
      { transform: 'none' },
      { transform: 'scale(1.09, .84)', offset: 0.15 },
      { transform: 'translateY(-23%) rotate(-8deg) scale(.95, 1.08)', offset: 0.46 },
      { transform: 'scale(1.06, .93)', offset: 0.8 },
      { transform: 'none' },
    ], { duration: 470, easing: 'ease-in-out' })
  }

  return (
    <span
      aria-hidden="true"
      className={cn('fc-pet', className)}
      style={{ width: size, height: size }}
      onPointerEnter={look}
      onPointerMove={look}
      onPointerLeave={relax}
      onPointerCancel={relax}
      onPointerDown={hop}
    >
      {live ? (
        <span ref={sprite} className="fc-pet__sprite">
          <span className="fc-pet__tail" />
          <span className="fc-pet__head"><span className="fc-pet__eyes" /></span>
          <span className="fc-pet__wrap" />
        </span>
      ) : (
        <img src="/fachuan.svg" alt="" width={size} height={size} />
      )}
    </span>
  )
}
