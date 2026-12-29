import type { PageKey } from '../../../types'

export interface RectBox {
  x: number
  y: number
  left: number
  right: number
  top: number
  bottom: number
  w: number
  h: number
  valid: boolean
}

export function rectBoxOf(node: Element | null): RectBox {
  if (!node) {
    const w = typeof window !== 'undefined' ? window.innerWidth : 1280
    const h = typeof window !== 'undefined' ? window.innerHeight : 800
    return { x: w * 0.5, y: h * 0.5, left: 0, right: 0, top: 0, bottom: 0, w: 80, h: 80, valid: false }
  }
  const r = node.getBoundingClientRect()
  return {
    x: r.left + r.width * 0.5,
    y: r.top + r.height * 0.5,
    left: r.left,
    right: r.right,
    top: r.top,
    bottom: r.bottom,
    w: r.width,
    h: r.height,
    valid: r.width > 0 && r.height > 0,
  }
}

export function findPageCard(ref: PageKey): Element | null {
  return document.querySelector(`[data-mi="${ref.mi}"][data-p="${ref.p}"]`)
}

export function pageNormPoint(ref: PageKey, nx: number, ny: number): { x: number; y: number } {
  const card = findPageCard(ref)
  const r = rectBoxOf(card)
  return { x: r.left + r.w * nx, y: r.top + r.h * ny }
}

/**
 * 自动镜头垂直跟焦：当机甲移至下方页面或新切出段时，中栏滚动容器自动平滑下移，
 * 确保目标页落在「顶部停机坪以下、底部播放器以上」的安全甜区内。
 */
export function followScrollToElement(
  flowWrapEl: HTMLDivElement | null,
  target: Element | null,
  hudOpen: boolean,
  anchorRatio = 0.44,
): void {
  if (!flowWrapEl || !target) return
  const wrapR = flowWrapEl.getBoundingClientRect()
  const nodeR = target.getBoundingClientRect()
  const safeTop = wrapR.top + 82
  const safeBottom = wrapR.bottom - (hudOpen ? 152 : 76)
  const safeHeight = Math.max(120, safeBottom - safeTop)

  const targetCenterY = nodeR.top + Math.min(nodeR.height * 0.5, safeHeight * 0.45)
  const desiredScreenY = safeTop + safeHeight * anchorRatio
  const delta = targetCenterY - desiredScreenY

  if (Math.abs(delta) > 14) {
    const maxScroll = Math.max(0, flowWrapEl.scrollHeight - flowWrapEl.clientHeight)
    flowWrapEl.scrollTop = Math.max(0, Math.min(maxScroll, flowWrapEl.scrollTop + delta * 0.095))
  }
}
