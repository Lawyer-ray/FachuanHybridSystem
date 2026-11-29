import { describe, expect, it } from 'vitest'

import {
  CARD_GAP,
  CARD_GRID_PAD_X,
  CARD_MAX_COLS,
  CARD_MIN_WIDTH,
  CARD_WALL_MIN_WIDTH,
  INBOX_CARD_GRID_CLASS,
  cardColsForWidth,
  fitsCardWall,
} from './view-fit'

/**
 * 卡片墙的列数学（node 环境，纯函数）。
 *
 * 锁三件事：
 * 1. **永远不超过 5 列**。这是本次改动的硬约束——`auto-fill` 那条路在 2560px
 *    会出 7 列、3440px 出 11 列（材料包侧现在就是这样），收件箱不能重蹈。
 * 2. **边界不抖**：每一档的临界宽度必须"刚好够"（该档卡片宽 ≥ 300px），
 *    而不是差 1px 就掉一列。
 * 3. **断点表与类名同源**：类名里的 5 个阈值必须能从 `CARD_MIN_WIDTH` /
 *    `CARD_GAP` 推出来，改任一个常量都会让这条用例在类名对不上时红。
 */
describe('cardColsForWidth：列数', () => {
  // 每一档的临界宽度 = cols×300 + (cols−1)×12 + 32（32 = 栅格左右 px-4 之和）。
  // 差 1px 就该掉一档——这是"卡片永远 ≥ 300px 可读宽"的物理边界。
  it.each([
    [0, 1], // 还没量到（首帧 / jsdom 无布局）
    [-100, 1],
    [Number.NaN, 1],
    [320, 1],
    [643, 1], // 差 1px 不够两列
    [644, 2], // 2 × 300 + 12 + 32 = 644
    [955, 2],
    [956, 3], // 3 × 300 + 24 + 32 = 956
    [1267, 3],
    [1268, 4], // 4 × 300 + 36 + 32 = 1268
    [1579, 4],
    [1580, 5], // 5 × 300 + 48 + 32 = 1580
    [1788, 5], // 用户实际屏宽
  ])('%ipx → %i 列', (width, cols) => {
    expect(cardColsForWidth(width)).toBe(cols)
  })

  it('顶档封顶：再宽也不超过 CARD_MAX_COLS', () => {
    // 这两行是本次改动的核心断言 —— auto-fill 在同样宽度下会给出 7 / 11 列
    expect(cardColsForWidth(2560)).toBe(CARD_MAX_COLS)
    expect(cardColsForWidth(3440)).toBe(CARD_MAX_COLS)
    expect(cardColsForWidth(100_000)).toBe(CARD_MAX_COLS)
    expect(CARD_MAX_COLS).toBe(5)
  })
})

describe('fitsCardWall：够不够宽摆卡片墙', () => {
  it('两列起步才算成立', () => {
    expect(fitsCardWall(CARD_WALL_MIN_WIDTH - 1)).toBe(false)
    expect(fitsCardWall(CARD_WALL_MIN_WIDTH)).toBe(true)
    expect(fitsCardWall(1788)).toBe(true)
  })

  it('未量到宽度时如实返回 false，而不是当成"真的很窄"', () => {
    expect(fitsCardWall(0)).toBe(false)
    expect(fitsCardWall(Number.NaN)).toBe(false)
  })
})

describe('INBOX_CARD_GRID_CLASS：类名与阈值同源', () => {
  it('每一档的阈值都能从常量推出来', () => {
    const threshold = (cols: number) =>
      cols * CARD_MIN_WIDTH + (cols - 1) * CARD_GAP + CARD_GRID_PAD_X * 2
    expect(threshold(2)).toBe(CARD_WALL_MIN_WIDTH)
    // 类名里必须出现这几个由公式算出的数字；改常量而忘改类名时这里会红
    for (const cols of [2, 3, 4, 5]) {
      expect(INBOX_CARD_GRID_CLASS).toContain(`@min-[${threshold(cols)}px]:grid-cols-${cols}`)
    }
  })

  it('起点是单列，且不含 auto-fill（列数必须可封顶）', () => {
    expect(INBOX_CARD_GRID_CLASS).toContain('grid-cols-1')
    expect(INBOX_CARD_GRID_CLASS).not.toContain('auto-fill')
    expect(INBOX_CARD_GRID_CLASS).toContain(`gap-${CARD_GAP / 4}`) // gap-3 = 12px
  })

  it('没有第 6 列', () => {
    expect(INBOX_CARD_GRID_CLASS).not.toContain('grid-cols-6')
  })
})
