import { describe, expect, it } from 'vitest'

import {
  caseNumberValid,
  materialSlotMeta,
  normalizeCaseNumber,
  readinessFieldLabel,
  readinessModeLabel,
  readinessSummary,
} from './notices'

describe('materialSlotMeta：材料槽位四档', () => {
  it('ok/stale/miss/na 映射到绿/黄/红/灰', () => {
    expect(materialSlotMeta('ok')).toMatchObject({ tone: 'green', label: '齐全' })
    expect(materialSlotMeta('stale')).toMatchObject({ tone: 'yellow', label: '待更新' })
    expect(materialSlotMeta('miss')).toMatchObject({ tone: 'red', label: '缺件' })
    expect(materialSlotMeta('na')).toMatchObject({ tone: 'neutral', label: '不适用' })
  })
})

describe('readinessModeLabel / readinessSummary / readinessFieldLabel', () => {
  it('三种模式的中文名', () => {
    expect(readinessModeLabel('filing')).toBe('起诉条件')
    expect(readinessModeLabel('appeal')).toBe('答辩条件')
    expect(readinessModeLabel('other')).toBe('阶段未适配')
    expect(readinessModeLabel('weird')).toBe('weird')
  })

  it('汇总：全过 / 有未过 / 无校验', () => {
    expect(readinessSummary(3, 3)).toBe('全部通过（3/3）')
    expect(readinessSummary(1, 3)).toBe('2 项未通过（已过 1/3）')
    expect(readinessSummary(0, 0)).toBe('本阶段暂无专项校验')
  })

  it('把后端模型字段翻成中文数据源名', () => {
    expect(readinessFieldLabel('Case.parties[].legal_status')).toBe('当事人登记')
    expect(readinessFieldLabel('Case.supervising_authorities[]')).toBe('管辖法院')
    expect(readinessFieldLabel('CaseMaterial')).toBe('已归案材料')
    expect(readinessFieldLabel('')).toBe('')
  })
})

describe('案号规范化', () => {
  it('去首尾空白、全角括号转半角', () => {
    expect(normalizeCaseNumber('  （2025）粤0605民初1234号 ')).toBe('(2025)粤0605民初1234号') // privacy-allow 虚构案号
  })

  it('非空才合法', () => {
    expect(caseNumberValid('  ')).toBe(false)
    expect(caseNumberValid('（2025）粤0605民初1234号')).toBe(true) // privacy-allow 虚构案号
  })
})
