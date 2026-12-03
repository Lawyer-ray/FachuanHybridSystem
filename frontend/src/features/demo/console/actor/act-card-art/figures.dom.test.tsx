// @vitest-environment jsdom
/**
 * 六张过场卡插图的纪律测试（`act-card-art/*.tsx`，画布与共享件在 `shared.tsx`）。
 *
 * 这些图没有交互、没有状态，所以测试只守**写在头注释里的那几条素材与动效纪律**——
 * 每一条都对应一次真机翻车，改图的人不会主动回头看头注释：
 *
 * 1. **不许循环动效**：卡要在投影上停几十秒，任何 `infinite` 都会变成干扰；
 * 2. **动效用独立属性（`translate:` / `rotate:`），不许写 `transform:`**：第一版写成
 *    `transform: translateY()`，把定位用的表现属性 `transform="translate(x y)"` 整个覆盖掉，
 *    实测六张图全塌到左上角（两页纸叠成一张）；
 * 3. **`prefers-reduced-motion` 整条关掉**，而且关掉的是装饰（横扫光带 / 换名前的旧字），
 *    不是内容；
 * 4. **不许外链图片 / 位图**：卡上只能是内联 SVG。外链图和动图在投屏上会先闪一下白，
 *    而且断网就没了；
 * 5. **每张图共享同一条光带与落定勾**：这六张讲的是同一件事（「机器在读这一叠」），
 *    节奏放在画布层统一，不在各图里各抄一份；
 * 6. **插图对屏幕阅读器是装饰**：`aria-hidden` + `role="presentation"` + `focusable="false"`，
 *    真正要念的是左边那句话。
 */
import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import type { ActCardArtKey } from '../cards'
import { ActCardArt } from '../ActCardArt'

const ART_KEYS: readonly ActCardArtKey[] = [
  'paper-stack',
  'repeat-typing',
  'returned-check',
  'sms-copy',
  'empty-archive',
  'deadline-calendar',
]

function renderFigure(art: ActCardArtKey): { container: HTMLElement; svg: SVGSVGElement } {
  const { container } = render(<ActCardArt art={art} />)
  const svg = container.querySelector('svg')
  if (!(svg instanceof SVGSVGElement)) throw new Error(`${art} 没画出 SVG`)
  return { container, svg }
}

/**
 * 画布里那份内联动效样式表（`shared.tsx` 的 Frame 带进来的），**去掉注释**：
 * 注释里举的正是反例（「第一版写成 transform: translateY()」），判据只看真规则。
 */
function motionCssOf(svg: SVGSVGElement): string {
  const raw = svg.querySelector('style')?.textContent
  if (!raw) throw new Error('插图没有内联动效样式表（Frame 应该带一份）')
  return raw.replace(/\/\*[\s\S]*?\*\//g, '')
}

describe('插图素材纪律', () => {
  it('只用内联图形：没有 <image> / <img> / 外链 href（外链图断网就没了，投屏还会闪白）', () => {
    for (const art of ART_KEYS) {
      const { container } = renderFigure(art)
      expect(container.querySelectorAll('image, img'), `${art} 用了位图`).toHaveLength(0)
      expect(container.querySelectorAll('[href], [xlink\\:href]'), `${art} 引了外部资源`).toHaveLength(0)
    }
  })

  it('每张都是装饰：aria-hidden + role=presentation + focusable=false（要念的是左边那句话）', () => {
    for (const art of ART_KEYS) {
      const { svg } = renderFigure(art)
      expect(svg.getAttribute('aria-hidden'), `${art} 会被屏幕阅读器念出来`).toBe('true')
      expect(svg.getAttribute('role')).toBe('presentation')
      expect(svg.getAttribute('focusable')).toBe('false')
    }
  })

  it('每张都带同一条横扫光带与落定勾（「机器在读」的节奏由画布层统一）', () => {
    for (const art of ART_KEYS) {
      const { svg } = renderFigure(art)
      expect(svg.querySelectorAll('.fc-sweep').length, `${art} 少了横扫光带`).toBe(1)
      expect(svg.querySelectorAll('.fc-tick').length, `${art} 少了落定勾`).toBe(1)
    }
  })
})

describe('动效纪律（改 shared.tsx 之前先读这里）', () => {
  it('只跑一次、跑完即静：样式表里没有 infinite', () => {
    for (const art of ART_KEYS) {
      const { svg } = renderFigure(art)
      expect(motionCssOf(svg)).not.toMatch(/infinite/)
    }
  })

  it('用独立属性 translate / rotate，一行 transform 都不写（写了会把定位用的 transform 覆盖掉，六张图全塌到左上角）', () => {
    const css = motionCssOf(renderFigure('paper-stack').svg)
    // `transform-box` / `transform-origin` 是允许的（它们不是 `transform:` 简写）
    expect(css).not.toMatch(/transform:/)
    expect(css).toContain('translate: 0 9px')
    expect(css).toContain('rotate: -32deg')
    expect(css).toContain('transform-box: fill-box')
  })

  it('prefers-reduced-motion 全关：动效置 none，纯装饰（光带 / 换名前的旧字）直接不显示', () => {
    const css = motionCssOf(renderFigure('sms-copy').svg)
    expect(css).toContain('@media (prefers-reduced-motion: reduce)')
    expect(css).toContain('.fc-in, .fc-fade, .fc-pop, .fc-draw, .fc-straighten, .fc-swap { animation: none')
    expect(css).toContain('.fc-sweep, .fc-out { display: none')
  })
})

describe('内容对得上卡上的话', () => {
  it('纸堆那张画的是「扫描件 → 转正后的名字」（卡上「改名」两个字的画面依据）', () => {
    const { svg } = renderFigure('paper-stack')
    const text = svg.textContent ?? ''
    expect(text).toContain('扫描件(1).pdf')
    expect(text).toContain('微信聊天记录')
    // 四页纸一个不少：旧名字被划掉、新名字换上来，两批数量必须一样
    expect(svg.querySelectorAll('text').length).toBe(8)
  })
})
