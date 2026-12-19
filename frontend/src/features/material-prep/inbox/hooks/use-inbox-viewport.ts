import { useCallback, useMemo, useState, type FocusEvent } from 'react'

import type { InboxRow } from '../types'

type Notify = (entry: IntersectionObserverEntry) => void

export interface InboxItemViewport {
  observe: (item: Element, notify: Notify) => () => void
  defer: boolean
}

/** 每个滚动容器只用一个观察器。子节点 ref 可能先于容器接上，也可能在翻页后才接上。 */
function createViewport() {
  const listeners = new Map<Element, Notify>()
  let observer: IntersectionObserver | undefined

  function rootRef(root: HTMLDivElement | null) {
    if (!root) return
    // 上下各预渲染约一屏；观察滚动区而不是页面视口，否则内层 overflow 会裁掉预留区。
    observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) listeners.get(entry.target)?.(entry)
      },
      { root, rootMargin: '768px 0px' },
    )
    for (const item of listeners.keys()) observer.observe(item)
    return () => {
      observer?.disconnect()
      observer = undefined
    }
  }

  function observe(item: Element, notify: Notify) {
    listeners.set(item, notify)
    observer?.observe(item)
    return () => {
      observer?.unobserve(item)
      listeners.delete(item)
    }
  }

  return { rootRef, eager: { observe, defer: false }, deferred: { observe, defer: true } }
}

export function useInboxViewport(rows: InboxRow[], isCardWall: boolean) {
  const [viewport] = useState(createViewport)
  // IO 首次回调在绘制后：先铺约一屏（行约 64px，卡约 140px、最多五列），短列表直接全量。
  const firstScreen = isCardWall ? 40 : 24
  const enabled = rows.length > firstScreen && typeof IntersectionObserver !== 'undefined'
  const eager = useMemo(() => new Set(rows.slice(0, firstScreen).map((row) => row.id)), [rows, firstScreen])
  return {
    rootRef: enabled ? viewport.rootRef : undefined,
    forRow: (id: number) => {
      if (!enabled) return undefined
      return eager.has(id) ? viewport.eager : viewport.deferred
    },
  }
}

/**
 * 只回收行内细节，外壳和主按钮常驻，保留原生分组、栅格、滚动与 Tab 顺序。
 * null 表示真内容，0 表示从未测量（用响应式估高）。离开预渲染区时记录实际盒高，
 * 进入后撤掉占位高度，换行、徽标和展开附件仍由浏览器排版。
 */
export function useInboxItemViewport(viewport: InboxItemViewport | undefined, pinned: boolean) {
  const [height, setHeight] = useState<number | null>(viewport?.defer ? 0 : null)
  const [focused, setFocused] = useState(false)
  const observe = viewport?.observe
  const ref = useCallback(
    (item: HTMLElement | null) => {
      if (!item || !observe) return
      return observe(item, (entry) => {
        if (entry.isIntersecting || pinned) setHeight(null)
        else setHeight((previous) => previous ?? entry.boundingClientRect.height)
      })
    },
    [observe, pinned],
  )
  return {
    hidden: !!observe && !pinned && !focused && height !== null,
    height: height || undefined,
    // Tab 可以先于 IO 抵达；焦点在行内任何按钮上时都不能卸载它。
    itemProps: observe || focused
      ? {
          ref,
          onFocus: () => setFocused(true),
          onBlur: (event: FocusEvent<HTMLElement>) => {
            if (!event.currentTarget.contains(event.relatedTarget)) setFocused(false)
          },
        }
      : undefined,
  }
}
