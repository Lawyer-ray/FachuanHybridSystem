import { useCallback, useRef, useState } from 'react'

/**
 * 右栏宽度的 localStorage 键（跨会话保留：律师的屏幕与阅读习惯是稳定的）。
 *
 * ## 为什么已经到了 v3
 *
 * 每次改默认宽都得换键，否则老用户存档里的旧值会**盖住**新默认值——表现为
 * 「改了默认宽但看起来没生效」。v1→v2 是把 256 砍成 128；v2→v3 是把 128 换回
 * 「装得下正文」的宽：128 那次直接砍掉一半，砍完右栏一行只剩六七个字，
 * 一整句对账原文被弓成一条竖线，双引擎对照卡变成两根柱状条。
 *
 * 换键的代价是用户要重拖一次，所以只在默认值真的变了时才换；
 * 在 `readMetaWidth` 里拿数值去「迁就」旧值会让语义变复杂，且分不清
 * 「用户主动设的 128」与「旧默认值的 128」。
 */
export const META_WIDTH_STORAGE_KEY = 'mp.meta.width.v3'
const KEY = META_WIDTH_STORAGE_KEY

/**
 * 正文可读下限 / 上限。
 *
 * 128px 只够「字段便签」（两三个汉字 + 一个页码）。右栏真正的内容是**成句文本**：
 * 「对账单发您邮箱了，三个结算期一共386,000。」一句 22 个字，在 128px 里断成七行、
 * 每行六七个字——这不是紧凑，是读不了。360 是这句话能落在两行内的宽度下限，
 * 480 是再宽就开始白占中栏的原件面积。
 */
export const META_PROSE_MIN_WIDTH = 360
export const META_PROSE_MAX_WIDTH = 480

/**
 * 默认宽：随视口给，不写死一个数。
 *
 * 同一份界面会跑在笔记本（1366）、投屏（1600）与 2K 屏上。写死的值在窄屏上吃掉
 * 原件面积、在宽屏上又让右栏空荡荡；按视口 26% 取，再夹进上面那对上下限，
 * 三种屏观感一致。仍可从接缝处拖窄（下限仍是 `META_MIN_WIDTH`）——这里改的只是默认值。
 */
export function defaultMetaWidth(narrow: boolean): number {
  if (narrow) return META_WIDE_DEFAULT
  const vw = typeof window === 'undefined' ? 1440 : window.innerWidth
  return Math.min(META_PROSE_MAX_WIDTH, Math.max(META_PROSE_MIN_WIDTH, Math.round(vw * 0.26)))
}
/** 窄屏（浮层）下的默认宽：浮层盖在中栏上，太窄反而看不清，保持一屏可读 */
export const META_WIDE_DEFAULT = 296

/**
 * 拖动下限 / 上限。
 *
 * 下限必须 ≤ 默认宽，否则 `clamp()` 会把默认值立刻弹回去——这正是
 * 「改了默认值但看起来没生效」的典型原因。100 是「还能放一个页码按钮 +
 * 两三个汉字」的下限，留给「我就想让它极窄」的那部分用户。
 */
export const META_MIN_WIDTH = 100
export const META_MAX_WIDTH = 640

function clamp(v: number): number {
  return Math.min(META_MAX_WIDTH, Math.max(META_MIN_WIDTH, Math.round(v)))
}

/** 读档：localStorage 不可用（隐私模式 / SSR）时退回默认值，绝不抛。 */
export function readMetaWidth(): number | null {
  try {
    const raw = localStorage.getItem(KEY)
    if (!raw) return null
    const n = Number(raw)
    return Number.isFinite(n) ? clamp(n) : null
  } catch {
    return null
  }
}

/**
 * 右栏宽度 + 拖拽改宽。
 *
 * ## 为什么拖拽手柄放在右栏左缘
 *
 * 右栏贴屏幕右缘，把手放它右边在物理上不可达。放左缘（也就是中栏与右栏的接缝）
 * 拖拽方向与视觉直觉一致：往左拖变宽、往右拖变窄。
 *
 * ## 为什么宽度记 localStorage 而不是进 store/草稿
 *
 * 它是**纯显示偏好**：与具体材料包无关、不该进 Undo 栈、不该随草稿同步给后端。
 * 换一个材料包打开阅读器，栏宽保持原样才是符合直觉的行为。
 *
 * ## 拖拽期间不写 localStorage
 *
 * pointermove 每帧都写会在拖动时产生几百次同步 IO（localStorage 是阻塞的），
 * 大 width 下能明显拖慢渲染。改为拖拽期间只更新 state，pointerup 落一次盘。
 */
export function useMetaWidth(narrow: boolean) {
  // 初始值：存档优先；没有存档时给默认（窄屏抽屉另有一套固定宽，由 CSS 管）
  const [width, setWidth] = useState<number>(() => readMetaWidth() ?? defaultMetaWidth(narrow))
  const draggingRef = useRef(false)
  const startRef = useRef({ x: 0, w: 0 })

  const persist = useCallback((w: number) => {
    try {
      localStorage.setItem(KEY, String(w))
    } catch {
      // 隐私模式/配额满：宽度只在本次会话生效，不影响使用
    }
  }, [])

  const onPointerDown = useCallback(
    (e: React.PointerEvent) => {
      e.preventDefault()
      draggingRef.current = true
      startRef.current = { x: e.clientX, w: width }
      try {
        ;(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
      } catch {
        /* noop */
      }
    },
    [width],
  )

  const onPointerMove = useCallback((e: React.PointerEvent) => {
    if (!draggingRef.current) return
    // 往左拖 → 变宽，所以取差值取反
    setWidth(clamp(startRef.current.w + (startRef.current.x - e.clientX)))
  }, [])

  const endDrag = useCallback(
    (e: React.PointerEvent) => {
      if (!draggingRef.current) return
      draggingRef.current = false
      try {
        ;(e.currentTarget as HTMLElement).releasePointerCapture(e.pointerId)
      } catch {
        /* noop */
      }
      // 落盘：用函数式读最新值，避免闭包里拿到拖拽起始的旧 width
      setWidth((w) => {
        persist(w)
        return w
      })
    },
    [persist],
  )

  return { width, onPointerDown, onPointerMove, endDrag, dragging: draggingRef }
}
