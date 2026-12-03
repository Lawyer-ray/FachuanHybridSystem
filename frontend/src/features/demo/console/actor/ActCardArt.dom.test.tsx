// @vitest-environment jsdom
/**
 * 插图入口（`ActCardArt.tsx`）的分派契约：一个 `art` 键换一张纯 SVG。
 *
 * 这里只锁「键 → 图」这一步（画面本身的内容与动效纪律见 `act-card-art/figures.dom.test.tsx`）：
 *
 * 1. **六个键都能换出一张画了东西的 SVG**：`cards.ts` 里 `art` 只是一串字符，
 *    画面却分散在 `act-card-art/` 的六个文件里——分派漏一个，那一幕的卡右半边就是空的；
 * 2. **没登记的键什么都不画、也不抛错**：数据先落地、图后补时，卡本身照样亮得起来，
 *    不至于整幕演不了（`cardForAct` 找不到幕时也是这条思路）。
 */
import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { ACT_CARDS, type ActCardArtKey } from './cards'
import { ActCardArt } from './ActCardArt'

/** `act-card-art/` 里实现的六张图（新增键必须同时补一张图） */
const ART_KEYS: readonly ActCardArtKey[] = [
  'paper-stack',
  'repeat-typing',
  'returned-check',
  'sms-copy',
  'empty-archive',
  'deadline-calendar',
]

describe('ActCardArt：art 键 → 一张 SVG', () => {
  it('六个 art 键各换出一张画了东西的 400×380 内联 SVG', () => {
    for (const art of ART_KEYS) {
      const { container, unmount } = render(<ActCardArt art={art} />)
      const svg = container.querySelector('svg')
      expect(svg, `${art} 没画出任何 SVG`).toBeTruthy()
      expect(svg?.getAttribute('viewBox'), `${art} 的坐标系变了`).toBe('0 0 400 380')
      expect(
        container.querySelectorAll('rect, path, circle, line, text, polyline, polygon').length,
        `${art} 画成了一片空白`,
      ).toBeGreaterThan(3)
      unmount()
    }
  })

  it('没登记的 art 键什么都不画（数据先落地、图后补时卡本身还能亮）', () => {
    const { container } = render(<ActCardArt art={'not-a-figure' as ActCardArtKey} />)
    expect(container.firstChild).toBeNull()
  })

  it('cards.ts 里用到的键都在分派表里（少一个，那一幕的卡右半边就是空的）', () => {
    for (const card of ACT_CARDS) {
      expect(ART_KEYS, `${card.actId} 用的 ${card.art} 没有对应的图`).toContain(card.art)
    }
  })
})
