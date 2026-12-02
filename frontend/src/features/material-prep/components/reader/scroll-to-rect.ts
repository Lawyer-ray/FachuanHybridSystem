import type { EngineBlockRect } from '../../types'

/**
 * 把视口滚到「某页上某个块框」的位置。
 *
 * ## 为什么不能只 scrollIntoView(页)
 *
 * 一个扫描页在屏幕上有上千像素高。只滚到页顶的话，律师看到的仍然是整页图，
 * 还得自己往下找那一行——而他刚点的是一条「第 9 页这处两个引擎读得不一样」。
 * 滚到框的位置才是「带我去出问题的地方」。
 *
 * ## 坐标口径
 *
 * `rect.y` 是**相对页面图像**归一化的 0–1（与 `PositionedBlock.rect` 同一套）。
 * 乘上页面元素的 `getBoundingClientRect().height` 得到像素偏移。
 *
 * ## 为什么留 1/3 视口的余量
 *
 * 把目标框顶到屏幕最上沿会失去上下文（看不到前后文，判断不了这是什么表、
 * 哪一栏）。留 1/3 视口让它落在偏上位置，前后文都在。
 *
 * ## 没有坐标时什么都不做
 *
 * 约 11% 的分歧没有块坐标（后端没匹配到 block）。这时**不伪造精度**——
 * 调用方已先做了「只跳页」，这里直接返回即可。
 */
const PAGE_TOP_DELAY_MS = 260
/** 元素还没挂上时的重试间隔（切段后页卡要等一帧才进 DOM） */
const RETRY_DELAY_MS = 220
const VIEWPORT_HEADROOM_RATIO = 1 / 3

/**
 * 找**真正在滚的那个祖先**。
 *
 * 为什么要这一层：阅读器根节点是 `fixed inset-0`，中栏页流自己 `overflow-y-auto`，
 * 所以 `window.scrollTo()` **什么都不会发生**（window 根本不滚）。旧实现用的就是
 * window.scrollTo，症状正是「双击引擎分歧只跳页、不落到那一行 / 看着像点了没反应」。
 */
function scrollableAncestor(el: HTMLElement): HTMLElement | null {
  let node: HTMLElement | null = el.parentElement
  while (node) {
    const style = getComputedStyle(node)
    if (/(auto|scroll)/.test(style.overflowY) && node.scrollHeight > node.clientHeight + 8) return node
    node = node.parentElement
  }
  return null
}

/** 把「某页上某个块框」滚到可视区偏上位置（留 1/3 视口上下文） */
function scrollToBox(el: HTMLElement, topY: number): void {
  const container = scrollableAncestor(el)
  if (container) {
    const box = el.getBoundingClientRect()
    const cbox = container.getBoundingClientRect()
    const target = container.scrollTop + (box.top - cbox.top) + box.height * topY - container.clientHeight * VIEWPORT_HEADROOM_RATIO
    container.scrollTo({ top: Math.max(0, target), behavior: 'smooth' })
    return
  }
  // 兜底：没有内滚容器（例如将来改成整页滚动）时仍按窗口滚
  const box = el.getBoundingClientRect()
  const target = window.scrollY + box.top + box.height * topY - window.innerHeight * VIEWPORT_HEADROOM_RATIO
  window.scrollTo({ top: Math.max(0, target), behavior: 'smooth' })
}

export function scrollToEngineRects(mi: number, page: number, rects: EngineBlockRect[]): void {
  const usable = rects.map((r) => r.rect).filter((r): r is NonNullable<typeof r> => !!r)
  if (usable.length === 0) return

  const topY = Math.min(...usable.map((r) => r.y))

  // 延后一拍：调用方通常先 scrollIntoView(页)，两次滚动立刻连发会互相打断，
  // 最终停在页顶而不是框上。等第一次落位后再按坐标微调；页卡还没挂上时再来一拍。
  const attempt = (extra: number): void => {
    window.setTimeout(() => {
      const el = document.querySelector<HTMLElement>(`[data-mi="${mi}"][data-p="${page}"]`)
      if (!el) {
        if (extra === 0) attempt(1)
        return
      }
      scrollToBox(el, topY)
    }, PAGE_TOP_DELAY_MS + extra * RETRY_DELAY_MS)
  }
  attempt(0)
}
