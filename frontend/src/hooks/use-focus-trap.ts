import { useEffect, useRef } from 'react'

/**
 * 抽屉的模态行为：Esc 关闭 + Tab 焦点圈定 + 关闭后把焦点还给原处 + 模态期间锁住 body 滚动。
 *
 * **为什么不改用 components/ui/sheet.tsx（Radix Dialog）**：Sheet 会把节点
 * portal 到 body 并接管挂载/卸载，本抽屉的调用方（材料预处理 Reader 的全屏层、
 * 合同文件夹的详情页）都依赖"抽屉是当前树的一部分"来拿 store 与 ref；且
 * Radix 的模态会改 aria-hidden，牵连 Reader 与 workbench 的既有 DOM 断言。
 * 收益（focus trap / Esc / aria / 滚动锁）用 30 行 Effect 就能拿全，
 * 所以按最小改动补齐无障碍，保留自绘壳层。真要统一视觉再换 Sheet 是有意的后续决定。
 *
 * **滚动锁**（审计 f-0005-f5 补）：声明了 aria-modal 就得挡住背景页滚动，否则滚轮落在
 * 遮罩上会链走背后页面、关了抽屉用户停在新的滚动位置。写 document.body（html 为 visible
 * 时它的 overflow 传播到视口），并还原保存的旧值而非硬写 ''：叠着开时逐个关闭才不提前解锁。
 *
 * 关闭时还原焦点：抽屉常由工具栏按钮打开，焦点丢回 body 会让键盘用户从头 Tab。
 *
 * **Esc 与 Tab 挂在两个不同的相**（2026-11-23 接 DetailDrawer 时修）：
 * - Tab 走 capture：必须在浏览器默认的 Tab 行为生效前拦下，否则焦点已经跑到背后页面了。
 * - Esc 走 bubble，并先看 `e.defaultPrevented`：抽屉里常有行内编辑（重命名的
 *   输入框自己在 onKeyDown 里用 Esc 取消）。若也在 capture 里 `stopPropagation`，
 *   那次按键根本到不了内层处理器，Esc 会变成「只关抽屉」而不是「取消编辑 + 关
 *   抽屉」。放 bubble 后目标元素的 onKeyDown 先跑，再轮到本 hook；内层若自己
 *   `preventDefault()` / `stopPropagation()`，就只取消编辑、不关抽屉。
 */
export function useFocusTrap(active: boolean, onClose: () => void) {
  const panelRef = useRef<HTMLElement>(null)
  // 最新 onClose 进 ref：调用方普遍传内联箭头函数，若 effect 依赖 onClose，
  // 抽屉打开期间父级每次重渲染都会先 cleanup（把焦点还给打开前旧元素）再 setup
  // （把焦点抢回 panel），抽屉内的行内编辑输入框会丢焦点。effect 只跟 active 走，
  // Esc 处理器从 ref 读最新回调。
  const onCloseRef = useRef(onClose)
  useEffect(() => {
    onCloseRef.current = onClose
  }, [onClose])

  useEffect(() => {
    if (!active) return
    const panel = panelRef.current
    const restoreTo = document.activeElement instanceof HTMLElement ? document.activeElement : null

    // 打开即把焦点移进抽屉。不这么做键盘用户第一次 Tab 是"从背后页面跳进来"，
    // 屏幕阅读器也不会宣布抽屉已打开（2026-11-24 端到端实测：Tab 圈定正确，
    // 但打开瞬间 focusInsideOnOpen=false）。容器需要 tabIndex=-1 才能被 focus。
    if (panel && !panel.contains(document.activeElement)) {
      panel.focus({ preventScroll: true })
    }

    // 锁 body 滚动：模态开着时滚轮不能滚走背后页面（还原见 cleanup）
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'

    const onTabKey = (e: KeyboardEvent) => {
      if (e.key !== 'Tab' || !panel) return
      // 焦点圈定：Tab / Shift+Tab 在抽屉内循环，不跑到背后的页面上
      const focusables = Array.from(
        panel.querySelectorAll<HTMLElement>(
          'a[href], button:not([disabled]), textarea, input, select, [tabindex]:not([tabindex="-1"])',
        ),
        // 只圈可见元素：隐藏的 input / 折叠区里的按钮不该进 Tab 序
      ).filter(isVisible)
      if (focusables.length === 0) return
      const first = focusables[0]!
      const last = focusables[focusables.length - 1]!
      const current = document.activeElement
      if (e.shiftKey && (current === first || !panel.contains(current))) {
        e.preventDefault()
        last.focus()
      } else if (!e.shiftKey && (current === last || !panel.contains(current))) {
        e.preventDefault()
        first.focus()
      }
    }

    const onEscapeKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.defaultPrevented) return
      onCloseRef.current()
      // 关完再挡住冒泡：祖先还有别的抽屉在开时不要一起关
      e.stopPropagation()
    }

    window.addEventListener('keydown', onTabKey, true)
    window.addEventListener('keydown', onEscapeKey)
    return () => {
      window.removeEventListener('keydown', onTabKey, true)
      window.removeEventListener('keydown', onEscapeKey)
      document.body.style.overflow = previousOverflow
      restoreTo?.focus()
    }
  }, [active])

  return { panelRef }
}

/**
 * 元素当前是否可见（隐藏容器里的元素不参与 Tab 循环）。
 *
 * 用 `getClientRects()` 判定而不是 `offsetParent`：**jsdom 里 offsetParent 恒为
 * null**（不做布局），用它会把这个抽屉的测试全变成「零个可聚焦元素」。
 * jsdom 里所有元素都没有矩形，此时按可见放行——测试要覆盖的是循环逻辑本身。
 */
function isVisible(el: HTMLElement): boolean {
  const rects = el.getClientRects()
  if (rects.length > 0) return true
  return navigator.userAgent.includes('jsdom')
}
