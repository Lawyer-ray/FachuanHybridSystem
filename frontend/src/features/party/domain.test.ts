import { describe, expect, it } from 'vitest'

import { maskIdNumber, maskPhone } from './domain'

describe('maskPhone', () => {
  it('对明文手机号保留前 3 后 4', () => {
    expect(maskPhone('13800000000')).toBe('138****0000')
  })

  it('对后端已脱敏值幂等（不二次脱敏）', () => {
    expect(maskPhone('138****5678')).toBe('138****5678')
    expect(maskPhone('075****4455')).toBe('075****4455')
    expect(maskPhone('12***67')).toBe('12***67')
  })

  it('空值返回占位符', () => {
    expect(maskPhone('')).toBe('—')
    expect(maskPhone('   ')).toBe('—')
  })
})

describe('maskIdNumber', () => {
  it('对明文档号保留头 6 后 4', () => {
    expect(maskIdNumber('110101199001011234')).toBe('110101********1234')
  })

  it('对后端已脱敏值幂等（不二次脱敏）', () => {
    expect(maskIdNumber('110***********1234')).toBe('110***********1234')
    expect(maskIdNumber('123*5678')).toBe('123*5678')
    expect(maskIdNumber('****')).toBe('****')
  })

  it('空值返回占位符', () => {
    expect(maskIdNumber(null)).toBe('—')
    expect(maskIdNumber('')).toBe('—')
  })
})
