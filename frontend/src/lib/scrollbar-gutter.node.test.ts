import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { describe, expect, it } from 'vitest'

/**
 * 全局滚动条槽位契约：`index.css` 必须给根滚动容器 `html` 预留 `scrollbar-gutter: stable`，
 * 否则任何触发 body 滚动锁的弹层（Radix Dialog / AlertDialog / 旧模态菜单）打开时滚动条消失，
 * 内容区可用宽度突变，fixed 顶栏和整页一起横移。
 *
 * 同时验证我们只归零了 react-remove-scroll 的 `margin-right` 槽宽补偿，没有把
 * `overflow: hidden` 的滚动锁一起关掉（模态弹窗仍应挡住背景页滚动）。
 */
const css = readFileSync(resolve(__dirname, '../index.css'), 'utf8')

function ruleBody(cssText: string, selectorPattern: RegExp): string {
  const match = selectorPattern.exec(cssText)
  if (!match) throw new Error(`index.css 里没找到 ${selectorPattern}`)
  const open = cssText.indexOf('{', match.index)
  const close = cssText.indexOf('}', open)
  return cssText.slice(open + 1, close)
}

describe('全局滚动条槽位：index.css', () => {
  it('html 规则声明 scrollbar-gutter: stable（不依赖下拉临时改 body）', () => {
    const htmlBlock = ruleBody(css, /(^|\n)\s*html\s*\{/)
    expect(htmlBlock).toMatch(/scrollbar-gutter\s*:\s*stable\s*;/)
  })

  it('body[data-scroll-locked] 归零 margin-right 补偿（避免稳定槽位下双重留白）', () => {
    expect(css).toMatch(/:root\s+body\[data-scroll-locked\]\s*\{[^}]*margin-right\s*:\s*0\s*!important/)
    expect(css).not.toMatch(/body\[data-scroll-locked\]\s*\{[^}]*overflow\s*:\s*(visible|auto)/)
  })
})
