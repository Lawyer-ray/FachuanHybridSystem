/**
 * 合同「服务期」的两条跨组件判据（纯函数，node 环境）。
 *
 * 为什么这点逻辑也值得测：同一条服务期被两个组件画（页顶周期轴 + 卡内进度条），
 * 判据一旦分叉就会出现「两条进度条」或「有日期却不画」这类只有在真机上才看得见的错。
 */
import { describe, expect, it } from 'vitest'

import { canDrawTermBar, contractTermFilled } from './term-domain'

describe('contractTermFilled', () => {
  it('起止日都填了才算齐', () => {
    expect(contractTermFilled({ from: '2026-01-01', to: '2026-12-31' })).toBe(true)
  })

  it('缺任一端都不算齐（只看合同字段，不拿名称推断兜底）', () => {
    expect(contractTermFilled({ from: '2026-01-01', to: '' })).toBe(false)
    expect(contractTermFilled({ from: '', to: '2026-12-31' })).toBe(false)
    expect(contractTermFilled({ from: '', to: '' })).toBe(false)
  })
})

describe('canDrawTermBar', () => {
  it('两端齐全才画轴（缺一就没法算比例，整条轴不渲染）', () => {
    expect(canDrawTermBar('2026-01-01', '2026-12-31')).toBe(true)
    expect(canDrawTermBar('2026-01-01', '')).toBe(false)
    expect(canDrawTermBar('', '2026-12-31')).toBe(false)
  })
})
