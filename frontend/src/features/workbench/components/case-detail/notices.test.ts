import { describe, expect, it } from 'vitest'

import {
  caseNumberValid,
  conflictLevelMeta,
  materialSlotMeta,
  normalizeCaseNumber,
  readinessModeLabel,
  readinessSummary,
} from './notices'

describe('conflictLevelMeta：后端三档 → 档位', () => {
  it('red / yellow / neutral 各映射到对应 tone 与文案', () => {
    expect(conflictLevelMeta('red')).toMatchObject({ tone: 'red', label: '确定冲突' })
    expect(conflictLevelMeta('yellow')).toMatchObject({ tone: 'yellow', label: '疑似冲突' })
    expect(conflictLevelMeta('neutral')).toMatchObject({ tone: 'neutral', label: '无法自动判定' })
  })

  it('未登记档位按需人工复核（绝不回落成绿色/无冲突）', () => {
    const meta = conflictLevelMeta('weird')
    expect(meta.tone).toBe('neutral')
    expect(meta.label).toBe('weird')
  })
})

describe('materialSlotMeta：材料槽位四档', () => {
  it('ok/stale/miss/na 映射到绿/黄/红/灰', () => {
    expect(materialSlotMeta('ok')).toMatchObject({ tone: 'green', label: '齐全' })
    expect(materialSlotMeta('stale')).toMatchObject({ tone: 'yellow', label: '待更新' })
    expect(materialSlotMeta('miss')).toMatchObject({ tone: 'red', label: '缺件' })
    expect(materialSlotMeta('na')).toMatchObject({ tone: 'neutral', label: '不适用' })
  })
})

describe('readinessModeLabel / readinessSummary', () => {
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
