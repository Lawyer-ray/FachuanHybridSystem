/**
 * 视口高度变量 `--app-vh`：1vh 折算成 px，供全站 `calc(var(--app-vh) * N)` 使用。
 *
 * ═══ 为什么不用原生 vh / dvh / svh ═══
 * 2026-12-26 平板真机实测（小米平板 21051182C / Android 13 / System WebView 159）：
 * 在本 App 的 WebView 里 `100vh`、`100dvh`、`100svh`、`100lvh` 全部解析成 **0px**，
 * `matchMedia('(min-height: 1px)')` 也是 false；同一台机器的 Chrome 里 `100dvh` 正常（572px）。
 * 后果：所有 `max-h-[85vh]` / `max-h-[calc(100dvh-2rem)]` 的弹窗被压成一条标题栏
 * （「新建项目」只剩标题 + 关闭按钮），`min-h-screen` 也失效。
 *
 * `window.innerHeight` 与 `100%`（fixed 元素）在该 WebView 里是准的（615px），所以改成
 * 启动时实测视口高度写进 `--app-vh`，全站 CSS 只认这个变量（见 index.css 的 `:root`）。
 * 窗口缩放 / 旋转 / 软键盘弹出（adjustResize）时重算。
 *
 * 纯函数放在这里便于 jsdom 单测（见 viewport-height.dom.test.ts）。
 */

/** CSS 变量名：1vh 对应的像素数（如视口高 615px → `--app-vh: 6.15px`） */
export const APP_VH_VAR = '--app-vh'

/** 把视口高度（px）折算后写入根元素；非法值（<=0 / NaN）直接跳过，避免把 --app-vh 写坏 */
export function applyViewportHeight(height: number, root?: HTMLElement | null): boolean {
  const el = root ?? (typeof document !== 'undefined' ? document.documentElement : null)
  if (!el || !Number.isFinite(height) || height <= 0) return false
  el.style.setProperty(APP_VH_VAR, `${height / 100}px`)
  return true
}

/** 读当前布局视口高度：innerHeight 优先（WebView adjustResize 时随键盘收缩），退到 clientHeight */
export function readViewportHeight(): number {
  if (typeof window === 'undefined') return 0
  const inner = window.innerHeight
  if (Number.isFinite(inner) && inner > 0) return inner
  const el = typeof document !== 'undefined' ? document.documentElement : null
  return el ? el.clientHeight : 0
}

export function syncViewportHeight(): void {
  applyViewportHeight(readViewportHeight())
}

/**
 * 安装同步：立即写一次，并监听 resize / orientationchange / visualViewport resize。
 * 返回卸载函数（测试用；应用入口不卸载）。
 */
export function installViewportHeightSync(): () => void {
  if (typeof window === 'undefined') return () => {}
  syncViewportHeight()
  const onChange = () => syncViewportHeight()
  window.addEventListener('resize', onChange)
  window.addEventListener('orientationchange', onChange)
  const vv = window.visualViewport
  vv?.addEventListener('resize', onChange)
  return () => {
    window.removeEventListener('resize', onChange)
    window.removeEventListener('orientationchange', onChange)
    vv?.removeEventListener('resize', onChange)
  }
}
