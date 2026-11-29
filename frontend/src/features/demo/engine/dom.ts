/**
 * 演示引擎的 DOM 层：只认 `data-demo` 语义目标，不接受 CSS 选择器。
 *
 * 为什么这么硬：演示脚本改一次，页面结构可能跟着改；用 `.btn-primary:nth-child(2)`
 * 这种选择器，半年后一定点空，而且点空是**静默**的（观众只看到鼠标停在那儿）。
 * 目标缺失一律抛错，由播放器暂停并把错误打在屏幕上。
 */

export function targetElement(id: string): HTMLElement {
  const el = document.querySelector<HTMLElement>(`[data-demo="${CSS.escape(id)}"]`)
  if (!el) throw new Error(`演示目标不存在：${id}`)
  return el
}

/**
 * 等目标出现（最多 5 秒）。
 *
 * 为什么需要：演示页里的项目页组件是 **lazy chunk**，切到律师视角后 DOM 要等
 * chunk 拉完才出现；立即 querySelector 会报「目标不存在」——观众看到的是演示
 * 中断，而不是「慢了一拍」。轮询到出现为止，真没有才抛错。
 */
export async function waitForTarget(id: string, timeoutMs = 5000): Promise<HTMLElement> {
  const selector = `[data-demo="${CSS.escape(id)}"]`
  const deadline = performance.now() + timeoutMs
  for (;;) {
    const el = document.querySelector<HTMLElement>(selector)
    if (el) return el
    if (performance.now() > deadline) throw new Error(`演示目标不存在：${id}`)
    await new Promise((r) => window.setTimeout(r, 80))
  }
}

export function centerOf(el: HTMLElement): { x: number; y: number } {
  const r = el.getBoundingClientRect()
  return { x: r.left + r.width / 2, y: r.top + r.height / 2 }
}

/** 真实事件序列：React 的 onClick 只认冒泡到根的 click，必须给 bubbles */
export function dispatchClick(el: HTMLElement): void {
  // 只发 click：pointerdown/mousedown 在 jsdom 里会因构造参数差异抛错，而且
  // 演示里「按下的视觉」由光标层负责，不需要真的派发一整套指针事件。
  el.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }))
}

/**
 * 给 React 受控输入框写值。
 *
 * 直接 `el.value = x` 不会触发 React 的 onChange（React 在原型上装了 value setter），
 * 必须拿原型 setter 写、再派发 input 事件——这是仓库里多次踩过的坑。
 */
export function setNativeValue(el: HTMLInputElement | HTMLTextAreaElement, value: string): void {
  const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype
  const desc = Object.getOwnPropertyDescriptor(proto, 'value')
  // Reflect.apply 而不是把 setter 取出来单独调用：后者会丢 this，也会触发
  // `unbound-method`（setter 必须作用在具体元素上）。
  // eslint-disable-next-line @typescript-eslint/unbound-method -- 故意取出原型 setter，this 由 Reflect.apply 显式绑定到元素
  const setter = desc?.set
  if (typeof setter === 'function') Reflect.apply(setter, el, [value])
  else el.value = value
  el.dispatchEvent(new Event('input', { bubbles: true }))
}

/** 把一段文本逐字打进目标（调用方负责节拍） */
export function appendChar(el: HTMLElement, char: string): void {
  if (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement) {
    setNativeValue(el, el.value + char)
    return
  }
  if (el.isContentEditable) {
    el.textContent = (el.textContent ?? '') + char
    el.dispatchEvent(new InputEvent('input', { bubbles: true, data: char, inputType: 'insertText' }))
    return
  }
  throw new Error(`目标不可输入：${el.tagName}`)
}

/** 系统开了「减少动效」：光标不飞、文字一次落位 */
export function prefersReducedMotion(): boolean {
  return typeof window !== 'undefined' && !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
}

/** 一次性把整段文本写进输入框 / 可编辑区（减少动效或「帮我填」用） */
export function setText(el: HTMLElement, text: string): void {
  if (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement) {
    setNativeValue(el, text)
    return
  }
  if (el.isContentEditable) {
    el.textContent = text
    el.dispatchEvent(new InputEvent('input', { bubbles: true, data: text, inputType: 'insertText' }))
    return
  }
  throw new Error(`目标不可输入：${el.tagName}`)
}

export function focusTarget(el: HTMLElement): void {
  el.focus({ preventScroll: true })
}
