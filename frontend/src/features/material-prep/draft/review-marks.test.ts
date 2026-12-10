import { describe, expect, it } from 'vitest'

import { isReviewed, reviewKey, toggleReviewed } from './review-marks'

/**
 * 页级「已处理」标记的键与增删规则。
 *
 * 这些键会进草稿 JSON（`DraftState.reviewChecked`）：键漂了，律师已勾的
 * 「这页我看过了」就全失效；toggle 不幂等，点一下勾不上或取消不掉。
 */
describe('reviewKey', () => {
  it('形态固定为「种类:源:页号」，同一输入每次给出同一个键', () => {
    expect(reviewKey('doc_missing', 0, 23)).toBe('doc_missing:0:23')
    expect(reviewKey('doc_missing', 0, 23)).toBe(reviewKey('doc_missing', 0, 23))
  })

  it('源不同、页号不同、种类不同都是不同的键（互不串号）', () => {
    // 多份 PDF 的页号各自从 1 开始：同页不同源必须分开
    expect(reviewKey('doc_missing', 0, 5)).not.toBe(reviewKey('doc_missing', 1, 5))
    // 页号 2 不能被页号 23 的前缀骗过去
    expect(reviewKey('doc_missing', 0, 2)).not.toBe(reviewKey('doc_missing', 0, 23))
    // 三张清单共用 reviewChecked，靠种类前缀区分
    expect(reviewKey('doc_missing', 0, 5)).not.toBe(reviewKey('ocr_failed', 0, 5))
    expect(reviewKey('ocr_failed', 0, 5)).not.toBe(reviewKey('no_bbox', 0, 5))
  })
})

describe('isReviewed', () => {
  it('旧草稿没有 reviewChecked（undefined）时一律视为未处理', () => {
    expect(isReviewed(undefined, 'doc_missing:0:23')).toBe(false)
  })

  it('记录为空时视为未处理', () => {
    expect(isReviewed([], 'doc_missing:0:23')).toBe(false)
  })

  it('命中为已处理，未命中为未处理；同页不同源不算同一条', () => {
    expect(isReviewed(['doc_missing:0:23'], 'doc_missing:0:23')).toBe(true)
    expect(isReviewed(['doc_missing:0:23'], 'doc_missing:0:24')).toBe(false)
    expect(isReviewed(['doc_missing:0:23'], 'doc_missing:1:23')).toBe(false)
  })
})

describe('toggleReviewed', () => {
  it('旧草稿（undefined）上勾选：得到只含这一条的新记录', () => {
    expect(toggleReviewed(undefined, 'doc_missing:0:23')).toEqual(['doc_missing:0:23'])
  })

  it('连点两次回到原样（幂等：勾上再取消不留痕）', () => {
    const once = toggleReviewed([], 'doc_missing:0:23')
    expect(once).toEqual(['doc_missing:0:23'])
    expect(toggleReviewed(once, 'doc_missing:0:23')).toEqual([])
  })

  it('取消只移除这一条，其它页的标记保留', () => {
    expect(toggleReviewed(['doc_missing:0:23', 'doc_missing:0:42'], 'doc_missing:0:23')).toEqual([
      'doc_missing:0:42',
    ])
  })

  it('返回新数组且不改动传入数组（草稿是不可变状态，就地改不会触发保存）', () => {
    const input = ['doc_missing:0:23']
    const next = toggleReviewed(input, 'doc_missing:0:42')
    expect(input).toEqual(['doc_missing:0:23'])
    expect(next).not.toBe(input)
    expect(next).toEqual(['doc_missing:0:23', 'doc_missing:0:42'])
  })

  it('接受只读数组（草稿里那份可能被当作 ReadonlyArray 持有）', () => {
    const frozen = Object.freeze(['doc_missing:0:23'])
    expect(toggleReviewed(frozen, 'doc_missing:0:42')).toEqual(['doc_missing:0:23', 'doc_missing:0:42'])
    expect(frozen).toEqual(['doc_missing:0:23'])
  })

  it('历史数据里出现重复键时，取消一次就清干净', () => {
    expect(toggleReviewed(['doc_missing:0:23', 'doc_missing:0:23'], 'doc_missing:0:23')).toEqual([])
  })
})
