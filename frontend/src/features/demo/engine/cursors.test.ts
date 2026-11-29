import { describe, expect, it } from 'vitest'

import { bezierAt, controlPoint } from './cursors'

describe('光标路径', () => {
  it('贝塞尔在 t=0/1 时精确落在两端', () => {
    const from = { x: 10, y: 20 }
    const to = { x: 300, y: 400 }
    const ctl = controlPoint(from, to, 1)
    expect(bezierAt(from, ctl, to, 0)).toEqual(from)
    expect(bezierAt(from, ctl, to, 1)).toEqual(to)
  })

  it('控制点垂直于连线，且弯曲幅度有上限', () => {
    const from = { x: 0, y: 0 }
    const to = { x: 1000, y: 0 }
    const ctl = controlPoint(from, to, 1)
    // 垂直 = x 在中点、y 偏离 0；上限 70
    expect(ctl.x).toBeCloseTo(500, 5)
    expect(Math.abs(ctl.y)).toBeLessThanOrEqual(70)
    expect(Math.abs(ctl.y)).toBeGreaterThan(0)
  })
})
