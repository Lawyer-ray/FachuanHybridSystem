// @vitest-environment jsdom
/**
 * 过场卡的契约测试。锁五件事（都是「现场能不能过」，不是样式细节）：
 *
 * 1. 卡上只有一句话 + 一对「以前 / 现在」，**没有任何条目列表、也没有按钮**——
 *    写成「标题 + 副标题 + 三点」就是被比赛禁掉的 PPT 版式，这条挡的是设计漂移；
 * 2. **卡面不出现阿拉伯数字**（数据层守，不是靠肉眼）：数字一旦编上去，
 *    评委追问「怎么算的」就崩；真数字留给产品页面自己说；
 * 3. 四条路都能过：点卡面 / 按右下角 ▶ / 回车 / ESC（现场最怕「不知道该点哪」）；
 * 4. `onDismiss` **只发一次**——actor 是 `await` 它的，发两次会让剧本连着往下跑两拍；
 * 5. **卡不会自己消失**：没人点它就永远站着（零时长契约）。
 *    卡一旦自己前进，就会和讲解脱同步，而这一版设计全部的价值就在「站多久由人定」。
 * 6. **卡在屏上时点击不许穿透**：根节点必须显式写 `pointer-events-auto`。
 *    2026-12-03 现场 bug：卡背后的归档工作台（Radix Dialog）把 `body` 设成
 *    `pointer-events: none`，卡继承成 none → 看着在、点不动，**那一下就落到了工作台上**
 *    （实测落到「下载完整卷宗」，浏览器当场下载 PDF；换个坐标就是「确认归档」）。
 *    jsdom 不做命中测试，所以这条锁不住机制，只能锁那个**唯一的约定**：这个类还在不在。
 *    机制本身用 Playwright 验过：卡亮着 + 工作台开着时点下载按钮的坐标 → 卡散场、零下载。
 */

import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { ActCard } from './ActCard'
import { ACT_CARDS, cardForAct, type ActCardSpec } from './cards'

/** 散场淡出 200ms，留 50ms 余量 */
const LEAVE_ADVANCE_MS = 250

function setup(actId = 'preprocess') {
  const spec = cardForAct(actId)
  if (!spec) throw new Error(`这一幕的过场卡没登记：cards.ts 的 ACT_CARDS 少了 ${actId}`)
  const onDismiss = vi.fn()
  const view = render(<ActCard spec={spec} onDismiss={onDismiss} />)
  return { spec, onDismiss, view }
}

function leave() {
  act(() => {
    vi.advanceTimersByTime(LEAVE_ADVANCE_MS)
  })
}

/** 一张卡上所有会被念出来/打出来的字 */
function copyOf(spec: ActCardSpec): string {
  return [spec.eyebrow, spec.headline, spec.contrast.before, spec.contrast.after, spec.footnote ?? ''].join(' ')
}

describe('ActCard：幕前过场卡', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it('六幕都有卡，顺序与 acts.ts 一致', () => {
    expect(ACT_CARDS.map((card) => card.actId)).toEqual([
      'preprocess',
      'intake-oa',
      'seal-court',
      'court-sms',
      'archive',
      'renewal',
    ])
  })

  it('卡面不写数字（数据层守：正文里出现任何阿拉伯数字都算违规）', () => {
    for (const card of ACT_CARDS) {
      expect(copyOf(card), `${card.actId} 的文案里出现了数字`).not.toMatch(/\d/)
    }
  })

  it('版式是一张旧工具的图 + 一句话 + 一对以前/现在，没有条目列表', () => {
    vi.useFakeTimers()
    const { spec, view } = setup()
    expect(screen.getByRole('dialog')).toBeTruthy()
    // 卡面按数据里的 `\n` 折行，`getByText` 会归一化空白 → 用后半句对，别整串比
    expect(screen.getByText(/一页页转正/)).toBeTruthy()
    expect(screen.getByText('以前')).toBeTruthy()
    expect(screen.getByText(spec.contrast.before)).toBeTruthy()
    expect(screen.getByText('现在')).toBeTruthy()
    expect(screen.getByText(spec.contrast.after)).toBeTruthy()
    // 「条目列表」是 PPT 的语法：卡上一次都不许出现
    expect(view.container.querySelectorAll('li')).toHaveLength(0)
    // 卡面上**没有按钮**：散场只靠右下角胶囊那颗 ▶（台上不要出现两颗播放键）
    expect(view.container.querySelectorAll('button')).toHaveLength(0)
  })

  it('每一幕的卡都能单独渲染出来（不许有登记了却没实现的 art）', () => {
    vi.useFakeTimers()
    for (const card of ACT_CARDS) {
      const { unmount } = render(<ActCard spec={card} onDismiss={vi.fn()} />)
      expect(screen.getByText(card.contrast.after)).toBeTruthy()
      unmount()
    }
  })

  it('点卡面任意处即散场，且 onDismiss 只发一次', () => {
    vi.useFakeTimers()
    const { onDismiss } = setup()
    const card = screen.getByRole('dialog')
    fireEvent.click(card)
    fireEvent.click(card)
    leave()
    expect(onDismiss).toHaveBeenCalledTimes(1)
  })

  it('回车 / 空格 / ESC 都能过（现场最怕不知道点哪）', () => {
    vi.useFakeTimers()
    for (const key of ['Enter', ' ', 'Escape']) {
      const { onDismiss, view } = setup()
      fireEvent.keyDown(window, { key })
      leave()
      expect(onDismiss, `按键 ${JSON.stringify(key)} 没能散场`).toHaveBeenCalledTimes(1)
      view.unmount()
    }
  })

  it('根节点带 pointer-events-auto（否则 Radix 弹窗开着时整张卡点不动、点击穿透到工作台）', () => {
    vi.useFakeTimers()
    // 现场的真实前提：卡背后的归档工作台（Radix Dialog）开着 → body 被设成 none
    document.body.style.pointerEvents = 'none'
    try {
      const { view } = setup('archive')
      const root = view.container.firstElementChild as HTMLElement
      const cls = root.className
      expect(cls).toContain('pointer-events-auto')
      // 另外两条是同一条约定的另一半：盖满视口 + 高于所有弹窗（Radix Dialog 是 z-[130]）
      expect(cls).toContain('inset-0')
      expect(cls).toContain('z-[140]')
    } finally {
      document.body.style.pointerEvents = ''
    }
  })

  it('没人点就一直站着（零时长契约）', () => {
    vi.useFakeTimers()
    const { onDismiss } = setup()
    act(() => {
      vi.advanceTimersByTime(60_000)
    })
    expect(onDismiss).not.toHaveBeenCalled()
    expect(screen.getByRole('dialog')).toBeTruthy()
  })
})
