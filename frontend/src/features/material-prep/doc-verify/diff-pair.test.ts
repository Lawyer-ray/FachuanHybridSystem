/**
 * `diffPair` 的红框粒度：圈整颗数字，而不是从第一个不同字符开始。
 *
 * 为什么值得单测：这段 output 直接决定律师看到哪一截被红框圈住。按字符夹逼时
 * 「26,928.87 vs 20,000.00」只圈出「6,928.87」——开头的「2」留在框外，看着像断的；
 * 金额又是核对结论的第一现场，圈错位置等于让人回去重读原件。
 *
 * `diff-pair.ts` 是纯函数，默认 node 环境即可（见 vite.config.ts 的双环境策略）。
 */
import { describe, expect, it } from 'vitest'

import { diffPair } from './diff-pair'

describe('diffPair：整颗金额进红框', () => {
  it('两颗金额同时被改：红框从金额开头起，不吃掉半颗数字', () => {
    const diff = diffPair(
      '违约金 26,928.87 / 标的 374,928.87',
      '违约金 20,000.00 / 标的 368,000.00',
    )
    expect(diff.same).toBe(false)
    // 验收判据①：整段包含「26,928.87 / 标的 374,928.87」
    expect(diff.before.changed).toContain('26,928.87 / 标的 374,928.87')
    // 验收判据②：前缀不得停在「2」上（字符夹逼的失败形态）
    expect(diff.before.prefix.endsWith('2')).toBe(false)
    expect(diff.before.prefix).toBe('违约金 ')
    expect(diff.after.changed).toContain('20,000.00 / 标的 368,000.00')
  })

  it('只改一颗金额：千分位与小数点不拆词元，另一颗整颗留在公共后缀里', () => {
    const diff = diffPair(
      '标的 374,928.87 元，违约金 26,928.87 元',
      '标的 374,928.87 元，违约金 20,000.00 元',
    )
    expect(diff.before.changed).toBe('26,928.87')
    expect(diff.after.changed).toBe('20,000.00')
    expect(diff.before.suffix).toBe(' 元')
  })
})

describe('diffPair：中文里改字', () => {
  it('句子骨架不动、只换中间那个数字：数字整颗圈出来，前后文进前后缀', () => {
    const diff = diffPair('甲方应于 2026-01-15 前付款', '甲方应于 2026-02-15 前付款')
    expect(diff.before.prefix).toBe('甲方应于 2026-')
    expect(diff.before.changed).toBe('01')
    expect(diff.before.suffix).toBe('-15 前付款')
    expect(diff.after.changed).toBe('02')
  })

  it('中文词内改字：没有分词，整段连续中文一起进红框（模块头注明的局限）', () => {
    const diff = diffPair('北京市朝阳区人民法院', '北京市海淀区人民法院')
    expect(diff.before).toEqual({ prefix: '', changed: '北京市朝阳区人民法院', suffix: '' })
    expect(diff.after).toEqual({ prefix: '', changed: '北京市海淀区人民法院', suffix: '' })
  })
})

describe('diffPair：边界', () => {
  it('两侧完全相同 → same:true、changed 为空、整串进前缀', () => {
    const diff = diffPair('违约金 26,928.87', '违约金 26,928.87')
    expect(diff).toEqual({
      before: { prefix: '违约金 26,928.87', changed: '', suffix: '' },
      after: { prefix: '违约金 26,928.87', changed: '', suffix: '' },
      same: true,
    })
  })

  it('只有一侧为空（新增/删除）：整段算差异，空的那侧三段全空', () => {
    const added = diffPair('', '违约金 26,928.87')
    expect(added.same).toBe(false)
    expect(added.before).toEqual({ prefix: '', changed: '', suffix: '' })
    expect(added.after).toEqual({ prefix: '', changed: '违约金 26,928.87', suffix: '' })

    const removed = diffPair('违约金 26,928.87', null)
    expect(removed.before).toEqual({ prefix: '', changed: '违约金 26,928.87', suffix: '' })
    expect(removed.after).toEqual({ prefix: '', changed: '', suffix: '' })
  })

  it('两侧词元数不等：前缀/后缀不越界，多出来的部分算差异', () => {
    const diff = diffPair('违约金 26,928.87', '违约金 26,928.87 元')
    expect(diff.same).toBe(false)
    expect(diff.before).toEqual({ prefix: '违约金 26,928.87', changed: '', suffix: '' })
    expect(diff.after).toEqual({ prefix: '违约金 26,928.87', changed: ' 元', suffix: '' })
  })

  it.each([
    ['违约金 26,928.87 / 标的 374,928.87', '违约金 20,000.00 / 标的 368,000.00'],
    ['甲方应于 2026-01-15 前付款', '甲方应于 2026-02-15 前付款'],
    ['北京市朝阳区人民法院', '北京市海淀区人民法院'],
    ['违约金 26,928.87', '违约金 26,928.87 元'],
    ['', '违约金 26,928.87'],
    ['1,000.00', '2,000.00'],
  ])('三段拼回原串：%s → %s', (a: string, b: string) => {
    const diff = diffPair(a, b)
    expect(diff.before.prefix + diff.before.changed + diff.before.suffix).toBe(a)
    expect(diff.after.prefix + diff.after.changed + diff.after.suffix).toBe(b)
  })
})
