import { useRef, type PointerEvent } from 'react'

import { useMediaQuery } from '@/hooks/use-media'
import { cn } from '@/lib/utils'
import './squirrel-pet.css'

/**
 * 触屏点按时的尾巴整帧序列：九格精灵图先展开到最后一格，再逐格收卷。
 * 逐段 steps(1, end) 而不是过渡自定义属性——WebKit 会把自定义属性按小数插值，
 * 落到 background-position 上就是半格残片。
 */
const TAIL_FRAMES = [
  ...Array.from({ length: 9 }, (_, i) => ({
    offset: i * 0.05,
    easing: 'steps(1, end)',
    backgroundPositionY: `${i * 12.5}%`,
  })),
  ...Array.from({ length: 8 }, (_, i) => ({
    offset: 0.4 + (i + 1) * 0.075,
    easing: 'steps(1, end)',
    backgroundPositionY: `${(7 - i) * 12.5}%`,
  })),
]

/** 只响应图标内的指针；不监听整个页面，不接管外层链接的点击、焦点或键盘。 */
export function SquirrelPet({ size, className }: { size: number; className?: string }) {
  const live = useMediaQuery('(prefers-reduced-motion: no-preference)')
  const sprite = useRef<HTMLSpanElement>(null)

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
  }

  function relax() {
    if (sprite.current) delete sprite.current.dataset.curious
  }

  function hop(event: PointerEvent<HTMLSpanElement>) {
    const pet = sprite.current
    if (!pet || event.button !== 0) return
    // 触屏没有悬停，单次展开再收卷。动画结束不留 hover 状态，也不延迟外层导航。
    if (event.pointerType === 'touch') {
      pet.querySelector('.fc-pet__tail')?.animate?.(TAIL_FRAMES, { duration: 780, easing: 'linear' })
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
