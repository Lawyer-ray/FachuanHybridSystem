// @vitest-environment jsdom
/**
 * 演示演员的「手」（jsdom）。
 *
 * 这套东西是舞台上的最后一环：找错元素就是「点了个寂寞」，写错值就是「弹窗有字却不认当事人」。
 * 下面每个断言都对应一次真机翻车：
 *
 * | 被测 | 翻车形态 |
 * |:--|:--|
 * | `resolveTarget` 的可见性过滤 | 点到弹窗背后那个同名按钮 |
 * | `resolveTarget` 的 nth / 文案兜底 | 页面上两颗同名按钮时永远点第一颗 |
 * | `typeInto` 的原生 setter | 输入框里有字，React 的 onChange 不触发 → 利冲一个请求都没发 |
 * | `closeOpenDialogs` | 上一幕的 Radix 弹窗 z-[130] 把整幕盖住 |
 * | `waitForSettled` / `waitForMedia` | 页面还在骨架期就开演；PDF 阅读器只有骨架方框时被判「已就绪」 |
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  centerOf,
  clickElement,
  closeOpenDialogs,
  pressKey,
  resolveTarget,
  sleep,
  typeInto,
  waitForMedia,
  waitForSettled,
  waitForTarget,
} from './dom'

/** jsdom 里所有元素的 rect 都是 0，可见性过滤会把全部元素判成「不可见」——统一补一个真实矩形 */
function visible<T extends HTMLElement>(el: T, rect: { left?: number; top?: number; w?: number; h?: number } = {}): T {
  const left = rect.left ?? 10
  const top = rect.top ?? 20
  const width = rect.w ?? 100
  const height = rect.h ?? 40
  el.getBoundingClientRect = () =>
    ({
      left,
      top,
      width,
      height,
      right: left + width,
      bottom: top + height,
      x: left,
      y: top,
      toJSON: () => ({}),
    }) as DOMRect
  return el
}

function mount(html: string): void {
  document.body.innerHTML = html
  for (const el of Array.from(document.body.querySelectorAll<HTMLElement>('*'))) {
    visible(el)
    // jsdom 不实现 innerText（只有 textContent），而 findByText 读的是 innerText——
    // 不补这一手，所有按文案匹配的用例都会「命中不到」，测出来的是假失败。
    Object.defineProperty(el, 'innerText', { get: () => el.textContent ?? '', configurable: true })
  }
}

beforeEach(() => {
  document.body.innerHTML = ''
})

afterEach(() => {
  vi.restoreAllMocks()
  document.body.innerHTML = ''
})

describe('sleep', () => {
  it('令牌失效时立刻返回（胶囊被按 / 鼠标被接管要能打断整段等待）', async () => {
    const started = Date.now()
    await sleep(5000, () => false)
    expect(Date.now() - started).toBeLessThan(200)
  })

  it('令牌有效时睡满（用 1ms 验证「走到了时间点才醒」）', async () => {
    await expect(sleep(1)).resolves.toBeUndefined()
  })
})

describe('resolveTarget', () => {
  it('选择器命中就用它', () => {
    mount('<button id="a">新建项目</button>')
    const hit = resolveTarget({ selector: '#a' })
    expect(hit?.id).toBe('a')
  })

  it('选择器没命中时回落到文案匹配', () => {
    mount('<button>新建项目</button>')
    const hit = resolveTarget({ selector: '#missing', text: '新建项目' })
    expect(hit?.textContent).toBe('新建项目')
  })

  it('nth 用来区分同名按钮（页面上两颗「确认」时点第二颗）', () => {
    mount('<button>确认</button><button id="second">确认</button>')
    expect(resolveTarget({ text: '确认', nth: 1 })?.id).toBe('second')
  })

  it('隐藏 / 尺寸为零的元素不参与文案匹配（不点弹窗背后那颗）', () => {
    mount('<button id="behind">提交</button><button id="front">提交</button>')
    const behind = document.getElementById('behind') as HTMLElement
    behind.style.visibility = 'hidden'
    expect(resolveTarget({ text: '提交' })?.id).toBe('front')

    const front = document.getElementById('front') as HTMLElement
    visible(front, { w: 0, h: 0 })
    expect(resolveTarget({ text: '提交' })).toBeNull()
  })

  it('空文案 / 什么都没给 → null（调用方据此跳过这一拍，绝不卡死）', () => {
    mount('<button>提交</button>')
    expect(resolveTarget({ text: '   ' })).toBeNull()
    expect(resolveTarget({})).toBeNull()
  })

  it('只认可交互元素：说明文字里的同名词不算', () => {
    mount('<p>提交</p><button>提交</button>')
    expect(resolveTarget({ text: '提交' })?.tagName).toBe('BUTTON')
  })
})

describe('centerOf', () => {
  it('滚进视野并给出中心点（假光标要落在元素正中）', () => {
    mount('<button id="a">点我</button>')
    const el = document.getElementById('a') as HTMLElement
    el.scrollIntoView = vi.fn()
    expect(centerOf(el)).toEqual({ x: 60, y: 40 })
    expect(el.scrollIntoView).toHaveBeenCalledWith({ block: 'center', inline: 'center', behavior: 'smooth' })
  })
})

describe('clickElement', () => {
  it('先聚焦再 click（走真实事件流，React 合成事件才收得到）', () => {
    mount('<button id="a">点我</button>')
    const el = document.getElementById('a') as HTMLElement
    const onClick = vi.fn()
    const onFocus = vi.fn()
    el.addEventListener('click', onClick)
    el.addEventListener('focus', onFocus)

    clickElement(el)

    expect(onFocus).toHaveBeenCalledTimes(1)
    expect(onClick).toHaveBeenCalledTimes(1)
  })
})

describe('typeInto', () => {
  it('逐字写并派发 input 事件，末尾补 change', async () => {
    mount('<input id="name" />')
    const input = document.getElementById('name') as HTMLInputElement
    const events: string[] = []
    input.addEventListener('input', () => events.push('input'))
    input.addEventListener('change', () => events.push('change'))

    await typeInto(input, '甲公司诉乙公司', () => true, 0)

    expect(input.value).toBe('甲公司诉乙公司')
    // 先清空一次 + 每个字符一次
    expect(events.filter((e) => e === 'input')).toHaveLength('甲公司诉乙公司'.length + 1)
    expect(events.at(-1)).toBe('change')
  })

  it('令牌失效就地停下（不再继续打字，也不补 change）', async () => {
    mount('<textarea id="t"></textarea>')
    const el = document.getElementById('t') as HTMLTextAreaElement
    const onChange = vi.fn()
    el.addEventListener('change', onChange)

    await typeInto(el, '甲乙丙丁', () => false, 0)

    expect(onChange).not.toHaveBeenCalled()
    expect(el.value).toBe('')
  })

  it('textarea 也走同一条原生 setter 路径（React 的 tracker 只认它）', async () => {
    mount('<textarea id="t"></textarea>')
    const el = document.getElementById('t') as HTMLTextAreaElement
    await typeInto(el, 'AB', () => true, 0)
    expect(el.value).toBe('AB')
  })
})

describe('pressKey', () => {
  it('同时派发到当前焦点元素与 document（弹窗监听挂在 document 上）', () => {
    mount('<input id="i" />')
    const input = document.getElementById('i') as HTMLInputElement
    input.focus()
    const onInput = vi.fn()
    const onDoc = vi.fn()
    input.addEventListener('keydown', onInput)
    document.addEventListener('keydown', onDoc)

    pressKey('Escape')

    expect(onInput).toHaveBeenCalledTimes(1)
    // keydown 从焦点元素冒泡到 document 一次，再单独对 document 派发一次 —— 监听者只会更早收到
    expect(onDoc.mock.calls.length).toBeGreaterThanOrEqual(1)
  })
})

describe('closeOpenDialogs', () => {
  it('屏上没有弹窗时立刻返回（不白按 Escape）', async () => {
    const onDoc = vi.fn()
    document.addEventListener('keydown', onDoc)
    await closeOpenDialogs(() => true, 0)
    expect(onDoc).not.toHaveBeenCalled()
  })

  it('有打开的 Radix 弹窗就按 Escape 收（最多两下，嵌套抽屉也能收干净）', async () => {
    mount('<div role="dialog" data-state="open"><button>取消</button></div>')
    const onDoc = vi.fn()
    document.addEventListener('keydown', onDoc)

    await closeOpenDialogs(() => true, 0)

    expect(onDoc).toHaveBeenCalled()
  })
})

describe('waitForTarget', () => {
  it('目标已在场 → 立刻返回，不等满超时', async () => {
    mount('<button id="a">确认</button>')
    const hit = await waitForTarget({ selector: '#a' }, () => true, 2000)
    expect(hit?.id).toBe('a')
  })

  it('目标一直不出现且令牌失效 → 返回 null（不卡死整幕）', async () => {
    expect(await waitForTarget({ selector: '#nope' }, () => false, 2000)).toBeNull()
  })

  it('超时后最后再 resolve 一次（数据晚到也能点到）', async () => {
    expect(await waitForTarget({ selector: '#nope' }, () => true, 1)).toBeNull()
  })
})

describe('waitForMedia', () => {
  it('没有 img / canvas 时立刻返回', async () => {
    const started = Date.now()
    await waitForMedia(() => true, 3000)
    expect(Date.now() - started).toBeLessThan(200)
  })

  it('图片没画完就一直等（阅读器那种一页一图的地方不能被判「已就绪」）', async () => {
    mount('<main><img id="p1" src="x" /></main>')
    const img = document.getElementById('p1') as HTMLImageElement
    Object.defineProperty(img, 'complete', { value: false, configurable: true })
    Object.defineProperty(img, 'naturalWidth', { value: 0, configurable: true })

    const started = Date.now()
    await waitForMedia(() => true, 60)
    // 等到超时也不返回
    expect(Date.now() - started).toBeGreaterThanOrEqual(50)
  })
})

describe('waitForSettled', () => {
  it('正文长度稳定 + 页面不忙时返回', async () => {
    document.body.innerHTML = '<main>正文</main>'
    const started = Date.now()
    await waitForSettled(() => true, 900, 0)
    // 顺利返回（没有一直等到 900ms 上限）
    expect(Date.now() - started).toBeLessThan(880)
  })

  it('令牌失效立刻返回', async () => {
    const started = Date.now()
    await waitForSettled(() => false, 5000, 0)
    expect(Date.now() - started).toBeLessThan(200)
  })

  it('等待时间不足 minWait 时不算稳定（刚导航完「稳定地空着」不算就绪）', async () => {
    document.body.innerHTML = '<main></main>'
    const started = Date.now()
    await waitForSettled(() => true, 250, 5000)
    // minWait 大于 timeout → 全程只走「还不算稳定」分支，到点退出
    expect(Date.now() - started).toBeGreaterThanOrEqual(240)
  })
})

/**
 * 残差分支持（第二轮补测）。
 *
 * 这些分支之所以单独列出来，是因为它们**只有在异常/降级路径上才成立**，正常渲染永远走不到：
 * 元素没有 innerText 只好读 aria-label、页面还没 readyState=complete、骨架被胶囊自己的根节点包着、
 * 播放器里 img 已 complete 但 naturalWidth 仍是 0（解码失败/占位图）……
 * 演示现场最怕的正是「正常路径全好，一进降级路径就空演」，所以它们值得各钉一条。
 */
describe('dom.ts 降级分支', () => {
  it('元素没有 innerText 时读 aria-label（图标按钮只有 aria-label）', () => {
    document.body.innerHTML = '<button id="icon" aria-label="关闭预览"><svg></svg></button>'
    const el = document.getElementById('icon') as HTMLElement
    visible(el)
    Object.defineProperty(el, 'innerText', { get: () => '', configurable: true })

    expect(resolveTarget({ text: '关闭预览' })?.id).toBe('icon')
  })

  it('innerText 与 aria-label 都没有时按空串处理，不会误命中', () => {
    document.body.innerHTML = '<button id="blank"></button>'
    const el = document.getElementById('blank') as HTMLElement
    visible(el)
    Object.defineProperty(el, 'innerText', { get: () => '', configurable: true })

    expect(resolveTarget({ text: '任何文案' })).toBeNull()
  })

  it('没有焦点元素时按键派发到 body（弹窗里没输入框的场合）', () => {
    const original = Object.getOwnPropertyDescriptor(Document.prototype, 'activeElement')
    Object.defineProperty(document, 'activeElement', { get: () => null, configurable: true })
    const onBody = vi.fn()
    document.body.addEventListener('keydown', onBody)

    try {
      pressKey('Escape')
      expect(onBody).toHaveBeenCalled()
    } finally {
      document.body.removeEventListener('keydown', onBody)
      if (original) Object.defineProperty(Document.prototype, 'activeElement', original)
      delete (document as unknown as Record<string, unknown>).activeElement
    }
  })

  it('readyState 还没 complete 时判定「忙」，绝不提前开演', async () => {
    const original = Object.getOwnPropertyDescriptor(Document.prototype, 'readyState')
    Object.defineProperty(document, 'readyState', { get: () => 'loading', configurable: true })
    try {
      const started = Date.now()
      await waitForSettled(() => true, 260, 0)
      // 全程 busy → 只能等满超时，不会因为「正文稳定」提前返回
      expect(Date.now() - started).toBeGreaterThanOrEqual(240)
    } finally {
      if (original) Object.defineProperty(Document.prototype, 'readyState', original)
      delete (document as unknown as Record<string, unknown>).readyState
    }
  })

  it('胶囊自己的脉冲不算「忙」（只看 main 之外的计时器根节点要排除）', async () => {
    document.body.innerHTML =
      '<main><div data-demo-timer-root><span class="animate-pulse">表</span></div></main>'
    const started = Date.now()
    await waitForSettled(() => true, 900, 0)
    // 唯一骨架在 timer-root 里被排除 → 页面判定不忙 → 稳定后立刻返回（不等到超时）
    expect(Date.now() - started).toBeLessThan(880)
  })

  it('视口外的骨架也不算「忙」（阅读器懒渲染的页面卡）', async () => {
    document.body.innerHTML = '<main><div class="animate-pulse" id="off">骨架</div></main>'
    const el = document.getElementById('off') as HTMLElement
    visible(el, { top: window.innerHeight + 500 })
    const started = Date.now()
    await waitForSettled(() => true, 900, 0)
    expect(Date.now() - started).toBeLessThan(880)
  })

  it('页面一直有视口内骨架时，靠「正文 600ms 不再变化」放行（不无限等）', async () => {
    document.body.innerHTML = '<main>正文<div class="animate-pulse">骨架</div></main>'
    const el = document.querySelector('.animate-pulse') as HTMLElement
    visible(el)
    const started = Date.now()
    await waitForSettled(() => true, 2000, 0)
    // 稳定判据生效：远早于 2000ms 上限返回
    expect(Date.now() - started).toBeLessThan(1900)
  })

  it('waitForMedia 里令牌失效立刻退出（用户接管后不再等图）', async () => {
    mount('<main><img id="p" src="x" /></main>')
    const started = Date.now()
    await waitForMedia(() => false, 3000)
    expect(Date.now() - started).toBeLessThan(200)
  })

  it('图片已 complete 但 naturalWidth 为 0（解码失败/占位）仍算没画出来', async () => {
    mount('<main><img id="broken" src="x" /></main>')
    const img = document.getElementById('broken') as HTMLImageElement
    Object.defineProperty(img, 'complete', { value: true, configurable: true })
    Object.defineProperty(img, 'naturalWidth', { value: 0, configurable: true })

    const started = Date.now()
    await waitForMedia(() => true, 60)
    expect(Date.now() - started).toBeGreaterThanOrEqual(50)
  })
})
