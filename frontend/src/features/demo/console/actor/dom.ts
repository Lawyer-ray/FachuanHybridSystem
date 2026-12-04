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

/**
 * 真点击（会触发 React 处理器）。
 *
 * 必须按真实指针序列补发 `pointerdown` / `pointerup`，不能只 `click()`：
 * Radix 的下拉菜单在 **pointerdown** 上开、菜单项在 **pointerup** 上选中，只发 click 时
 * 「点「＋ 新建」→ 选一项」这类剧本永远打不开菜单（普通按钮不受影响：它只收到一次 click，
 * 见 `dom.dom.test.ts` 的 `clickElement` 用例）。
 */
export function clickElement(el: HTMLElement): void {
  el.focus?.()
  const opts = { bubbles: true, cancelable: true, button: 0 } as const
  // jsdom 早期版本没有 PointerEvent：退化成 MouseEvent，React 监听的仍是同名的原生事件
  const PointerCtor = typeof PointerEvent === 'function' ? PointerEvent : MouseEvent
  el.dispatchEvent(new PointerCtor('pointerdown', opts))
  el.dispatchEvent(new PointerCtor('pointerup', opts))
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
  /**
   * 必须用**原型上的原生 setter**。
   *
   * 这里原来是 `Reflect.set(el, 'value', value)`——看着等价，实际是错的：React 会给受控
   * input **在实例上**装一个 value 存取器（value tracker）。`Reflect.set` 命中的是那个实例
   * setter，于是 DOM 里字写进去了、tracker 的记账也同步改了，React 收到 input 事件时发现
   * 「tracker 的值 == 当前值」，判定"没变化"→ **onChange 不触发**。
   * 症状极隐蔽（第 2 幕实测）：输入框里明明有案子名，弹窗却显示「还没认出当事人」，
   * 利冲一个请求都没发。走原型 setter 才能让 React 的 tracker 记旧值、让事件被认成一次真变更。
   */
  const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype
  // eslint-disable-next-line @typescript-eslint/unbound-method -- 就是要拿原生 setter 再 call，不能绑 this
  const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set
  if (setter) setter.call(el, value)
  else el.value = value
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

/**
 * 收掉屏上还开着的弹窗 / 抽屉（最多两下 Escape：抽屉里还套一层时也要收干净）。
 *
 * 为什么开演前必须先收：第 2 幕刻意**停在「新建项目」弹窗上**（创建由主持人自己决定），
 * 于是下一幕开演时那张 Radix 对话框还在，`z-[130]` 会把整幕盖住——观众看到的是上一幕的弹窗，
 * 而主持人讲的是这一幕。收干净再走，才谈得上「点不点下一步都不影响后面几幕」。
 */
export async function closeOpenDialogs(alive: () => boolean, paceMs = 260): Promise<void> {
  for (let round = 0; round < 2; round += 1) {
    const open = document.querySelector('[role="dialog"][data-state="open"], dialog[open]')
    if (!open) return
    pressKey('Escape')
    await sleep(paceMs, alive)
  }
}

/** 敲一个键：项目里的弹窗/抽屉普遍监听 Escape（Dialog / Sheet 都挂在 document 上） */
export function pressKey(key: string): void {
  const target = document.activeElement ?? document.body
  for (const type of ['keydown', 'keyup'] as const) {
    target.dispatchEvent(new KeyboardEvent(type, { key, code: key, bubbles: true, cancelable: true }))
  }
  document.dispatchEvent(new KeyboardEvent('keydown', { key, code: key, bubbles: true, cancelable: true }))
}

/* ─────────────────────── 等页面真正就绪（现场最容易翻车的地方） ─────────────────────── */

/**
 * 页面是不是还在"加载中"：正文区还有骨架/转圈，或者文档没到 complete。
 *
 * 为什么只看 `<main>`：右下角胶囊自己的脉冲、倒计时图标都在 main 之外；把它们算进来
 * 会永远判定"忙"，这套等待就退化成了固定超时。
 */
function pageBusy(): boolean {
  if (document.readyState !== 'complete') return true
  // 只数**视口内**的骨架：阅读器的 45 张页卡是懒渲染，屏幕外的骨架永远不消失
  // （实测 4s 时仍有 41 个），把它们算进来会让"就绪判定"永远超时。
  const busy = Array.from(
    document.body.querySelectorAll(
      '[class*="animate-pulse"], [class*="animate-spin"], [class*="Skeleton"], [role="status"]',
    ),
  ).filter((el) => {
    if (el.closest('[data-demo-timer-root], [data-demo-pace-root]')) return false
    const r = el.getBoundingClientRect()
    const inViewport = r.bottom > 0 && r.top < window.innerHeight && r.width > 0 && r.height > 0
    return inViewport
  })
  return busy.length > 0
}

export async function waitForSettled(alive: () => boolean, timeoutMs = 9000, minWaitMs = 900): Promise<void> {
  const started = Date.now()
  let lastLen = -1
  let stableSince = 0
  while (Date.now() - started < timeoutMs) {
    if (!alive()) return
    // 用整页正文长度：阅读器是 fixed 覆盖层，不在 <main> 里（实测 main 恒为 0）
    const len = (document.body.innerText || '').length
    if (Date.now() - started < minWaitMs) {
      // 刚 navigate 完的头 900ms 里页面可能「稳定地空着」，这段时间不能算稳定
    } else if (len !== lastLen) {
      lastLen = len
      stableSince = Date.now()
    } else if (!pageBusy() || Date.now() - stableSince > 600) {
      // 正文长度连续 600ms 没变 = 数据已经画完（阅读器那种懒渲染的页卡骨架不影响这个判据）
      return
    }
    await new Promise((resolve) => window.setTimeout(resolve, 150))
  }
}

/**
 * 等目标出现再返回（找不到才放弃）。
 *
 * 同样是实测产物：项目页/归档工作台的按钮是数据回来后才挂上的，旧实现只查一次 DOM，
 * 查不到就写「（没找到目标，跳过）」——现场看到的是一次空演。
 */
export async function waitForTarget(
  target: CueTarget,
  alive: () => boolean,
  timeoutMs = 5000,
): Promise<HTMLElement | null> {
  const started = Date.now()
  while (Date.now() - started < timeoutMs) {
    const el = resolveTarget(target)
    if (el) return el
    if (!alive()) return null
    await new Promise((resolve) => window.setTimeout(resolve, 150))
  }
  return resolveTarget(target)
}

/**
 * 等可见的图片/画布画出来（PDF 阅读器那种一页一图的地方）。
 *
 * 为什么单独一条：阅读器的页卡是 `<img>`/`<canvas>`，**正文文字在切分完成前几乎为空**，
 * 只按"正文长度稳定"判会认为它早就好了——观众看到的却是骨架方框 + 假光标。
 */
export async function waitForMedia(alive: () => boolean, timeoutMs = 4000): Promise<void> {
  const started = Date.now()
  while (Date.now() - started < timeoutMs) {
    if (!alive()) return
    const imgs = Array.from(document.querySelectorAll<HTMLImageElement>('main img, [data-mi] img'))
    const pending = imgs.filter((img) => !img.complete || img.naturalWidth === 0).length
    const blanks = document.querySelectorAll('[data-mi] [class*="animate-pulse"]').length
    if (pending === 0 && blanks === 0) return
    await new Promise((resolve) => window.setTimeout(resolve, 150))
  }
}
