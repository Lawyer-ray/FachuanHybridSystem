/**
 * 财产线索的类型词表（`property-clue-types.ts`）。
 *
 * 这一份是**前端唯一一份**词表，但真相在后端 `PropertyClue.CLUE_TYPE_CHOICES`。
 * 于是它的正确性只有两条：① 顺序与取值跟后端一致；② 后端先加了一个类型、前端还没发版时，
 * **不要把未知值吞成空白**（律师看到「空白类型」会以为数据丢了，看到 `bank_card` 至少能去问）。
 */

import { describe, expect, it } from 'vitest'

import {
  CLUE_TYPE_LABEL,
  CLUE_TYPE_TONE,
  CLUE_TYPES,
  clueTypeLabel,
  clueTypeTone,
  isClueType,
  toClueType,
} from './property-clue-types'

describe('词表本身', () => {
  it('取值与顺序跟后端 choices 一致（银行 → 支付宝 → 微信 → 不动产 → 其他）', () => {
    expect(CLUE_TYPES).toEqual(['bank', 'alipay', 'wechat', 'real_estate', 'other'])
  })

  it('每个类型都有中文名与配色（漏一个 = 下拉框里出现空白项）', () => {
    for (const type of CLUE_TYPES) {
      expect(CLUE_TYPE_LABEL[type]).toBeTruthy()
      expect(CLUE_TYPE_TONE[type]).toBeTruthy()
    }
  })
})

describe('isClueType：白名单判定，不做断言式收窄', () => {
  it('五个合法值全认', () => {
    for (const type of CLUE_TYPES) expect(isClueType(type)).toBe(true)
  })

  it.each([['bankCard'], [''], [null], [undefined], ['BANK']])('%s → false', (value) => {
    expect(isClueType(value as string | null | undefined)).toBe(false)
  })
})

describe('toClueType：下拉框总得有个选中项', () => {
  it('合法值原样返回', () => {
    expect(toClueType('real_estate')).toBe('real_estate')
  })

  it.each([[null], [undefined], [''], ['后端的未来类型']])('未知值落默认 bank（不是留空）', (value) => {
    expect(toClueType(value as string | null | undefined)).toBe('bank')
  })
})

describe('clueTypeLabel：后端 label 优先，其次本地表，最后原样', () => {
  it('后端给了 label 就用后端的（前端发版落后时以服务端为准）', () => {
    expect(clueTypeLabel({ clue_type: 'bank', clue_type_label: '银行存款（对公）' })).toBe('银行存款（对公）')
  })

  it('后端没给 label 时查本地表', () => {
    expect(clueTypeLabel({ clue_type: 'alipay' })).toBe('支付宝账户')
  })

  it('未知类型原样显示，绝不吞成空白', () => {
    expect(clueTypeLabel({ clue_type: 'bank_card' })).toBe('bank_card')
    expect(clueTypeLabel({ clue_type: 'bank_card' })).not.toBe('')
  })
})

describe('clueTypeTone：未知类型给中性色，不崩', () => {
  it('不动产是紫色、三种钱袋子是蓝色、其他中性', () => {
    expect(clueTypeTone('real_estate')).toBe('purple')
    expect(clueTypeTone('bank')).toBe('blue')
    expect(clueTypeTone('wechat')).toBe('blue')
    expect(clueTypeTone('other')).toBe('neutral')
  })

  it('后端新增的类型 → neutral', () => {
    expect(clueTypeTone('crypto')).toBe('neutral')
  })
})
