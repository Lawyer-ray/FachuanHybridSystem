/**
 * 演示演员的「手」：找目标、真点击、真打字、可打断的等待。
 *
 * 为什么不用 testid / ref 数组：剧本要覆盖的是**真实产品页面**（归案弹窗、归档工作台、
 * 收法院短信卡……），往这些组件里塞演示专用 testid 就是把演示痕迹烙进生产代码。
 * 所以这里只认两种既有的、稳定的东西：CSS 选择器与**可见中文文案**。
 *
 * 为什么点击要 `scrollIntoView` + `element.click()` 两步：
 * - 不滚到视野里，假光标飞过去会落在屏幕外，观众只看到页面自己在跳；
 * - `click()` 走的是真实事件流（React 合成事件能收到），比 `dispatchEvent(MouseEvent)`
 *   少一层「要不要冒泡到 window」的猜测。
 */

import type { CueTarget } from './types'

/** 可打断的等待：给一个「令牌检查函数」，返回 false 就提前结束（用户按了胶囊 / 动了鼠标）。 */
export function sleep(ms: number, alive: () => boolean = () => true): Promise<void> {
  return new Promise((resolve) => {
    const started = Date.now()
    const tick = () => {
      if (!alive() || Date.now() - started >= ms) {
        resolve()
        return
      }
      window.setTimeout(tick, Math.min(80, ms))
    }
    window.setTimeout(tick, Math.min(80, ms))
  })
}

const INTERACTIVE = 'button, [role="button"], a, input, textarea, [data-demo-target]'

/** 按文案找可交互元素：只在 button / a / input 这类元素里找，避免命中说明文字。 */
function findByText(text: string, nth: number): HTMLElement | null {
  const probe = text.trim()
  if (!probe) return null
  const all = Array.from(document.querySelectorAll<HTMLElement>(INTERACTIVE))
  const hit = all.filter((el) => (el.innerText || el.getAttribute('aria-label') || '').includes(probe))
  // 可见性过滤：演示里最怕「点到了弹窗背后那个同名按钮」
  const visible = hit.filter((el) => {
    const rect = el.getBoundingClientRect()
    const style = window.getComputedStyle(el)
    return rect.width > 0 && rect.height > 0 && style.visibility !== 'hidden' && style.display !== 'none'
  })
  return visible[nth] ?? null
}

/** 定位一个目标；找不到返回 null（调用方据此跳过这一拍并记 note，绝不卡死） */
export function resolveTarget(target: CueTarget): HTMLElement | null {
  const nth = target.nth ?? 0
  if (target.selector) {
    const nodes = Array.from(document.querySelectorAll<HTMLElement>(target.selector))
    const hit = nodes[nth]
    if (hit) return hit
  }
  if (target.text) return findByText(target.text, nth)
  return null
}

/** 目标中心点（视口坐标）；顺带把元素滚进视野中间 */
export function centerOf(el: HTMLElement): { x: number; y: number } {
  el.scrollIntoView({ block: 'center', inline: 'center', behavior: 'smooth' })
  const rect = el.getBoundingClientRect()
  return { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 }
}

/** 真点击（会触发 React 处理器）。 */
export function clickElement(el: HTMLElement): void {
  el.focus?.()
  el.click()
}

/**
 * 用**原型上的原生 setter**写值：React 会给 input/textarea 的 value 装一个 value tracker，
 * 直接 `el.value = x` 只更新 DOM、不更新 tracker，随后 `onChange` 认为「值没变」而丢弃事件。
 *
 * 用 `Reflect.set` 而不是把 setter 取出来再 call：后者会被 `unbound-method` 规则拦下，
 * 而且脱离原型调用本就容易把 this 弄丢。
 */
function setNativeValue(el: HTMLInputElement | HTMLTextAreaElement, value: string): void {
  Reflect.set(el, 'value', value)
}

/**
 * 往受控输入框里逐字写：React 的 onChange 只认**原生 setter + input 事件**，
 * 直接 `el.value = x` 会让 React 的内部记录与 DOM 分叉，后续提交读到的是旧值。
 */
export async function typeInto(
  el: HTMLInputElement | HTMLTextAreaElement,
  text: string,
  alive: () => boolean,
  cpsMs = 45,
): Promise<void> {
  el.focus()
  setNativeValue(el, '')
  el.dispatchEvent(new Event('input', { bubbles: true }))
  for (const ch of text) {
    if (!alive()) return
    setNativeValue(el, (el.value ?? '') + ch)
    el.dispatchEvent(new Event('input', { bubbles: true }))
    await sleep(cpsMs, alive)
  }
  el.dispatchEvent(new Event('change', { bubbles: true }))
}

/** 敲一个键：项目里的弹窗/抽屉普遍监听 Escape（Dialog / Sheet 都挂在 document 上） */
export function pressKey(key: string): void {
  const target = document.activeElement ?? document.body
  for (const type of ['keydown', 'keyup'] as const) {
    target.dispatchEvent(new KeyboardEvent(type, { key, code: key, bubbles: true, cancelable: true }))
  }
  document.dispatchEvent(new KeyboardEvent('keydown', { key, code: key, bubbles: true, cancelable: true }))
}
