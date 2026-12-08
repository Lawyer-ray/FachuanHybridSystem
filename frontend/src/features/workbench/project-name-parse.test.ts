import { describe, expect, it } from 'vitest'

import {
  activeFragment,
  findPartySeparator,
  matchCauseFromTail,
  parseProjectName,
  replaceFragment,
  stripTail,
} from './project-name-parse'

/** 词库里有的案由（解析只认这些，认不出就不硬切） */
const CAUSES = ['买卖合同纠纷', '金融借款合同纠纷', '民间借贷纠纷', '劳动合同纠纷', '离婚纠纷']

describe('stripTail', () => {
  it('去掉「一案 / 案件 / 案」这类句尾', () => {
    expect(stripTail('甲诉乙买卖合同纠纷一案')).toBe('甲诉乙买卖合同纠纷')
    expect(stripTail('甲诉乙买卖合同纠纷案')).toBe('甲诉乙买卖合同纠纷')
    expect(stripTail('甲诉乙买卖合同纠纷')).toBe('甲诉乙买卖合同纠纷')
  })
})

describe('parseProjectName', () => {
  it('标准句式切成 原告 / 被告 / 案由 三段', () => {
    const r = parseProjectName('某市百货有限公司诉乙某买卖合同纠纷一案', CAUSES)
    expect(r.claimants).toEqual(['某市百货有限公司'])
    expect(r.defendants).toEqual(['乙某'])
    expect(r.cause).toBe('买卖合同纠纷')
  })

  it('多个当事人用「、」并列', () => {
    const r = parseProjectName('甲公司、乙公司诉丙某民间借贷纠纷', CAUSES)
    expect(r.claimants).toEqual(['甲公司', '乙公司'])
    expect(r.defendants).toEqual(['丙某'])
    expect(r.cause).toBe('民间借贷纠纷')
  })

  it('案由不在词库里就不硬切（整段留作被告，案由留空）', () => {
    const r = parseProjectName('甲诉乙某某奇怪纠纷', CAUSES)
    expect(r.claimants).toEqual(['甲'])
    expect(r.defendants).toEqual(['乙某某奇怪纠纷'])
    expect(r.cause).toBe('')
  })

  it('公司名里含「纠纷」也不会被截成案由（只做后缀匹配）', () => {
    const r = parseProjectName('某纠纷调解中心诉乙买卖合同纠纷', CAUSES)
    expect(r.claimants).toEqual(['某纠纷调解中心'])
    expect(r.defendants).toEqual(['乙'])
    expect(r.cause).toBe('买卖合同纠纷')
  })

  it('没有「诉」的句子（非诉/顾问）不强拆', () => {
    expect(parseProjectName('某某集团常年法律顾问服务合同', CAUSES)).toEqual({
      claimants: [],
      defendants: [],
      cause: '',
    })
    expect(parseProjectName('', CAUSES)).toEqual({ claimants: [], defendants: [], cause: '' })
  })

  /**
   * 合同识别的草稿名是后端生成的（`build_contract_name`），常见句式就是「…诉讼代理」。
   * 以前这里按第一个「诉」切，切出来是原告「某某贸易有限公司_买卖合同纠纷一审」「二审」
   * + 被告「讼代理」——三个假当事人全部进名册，还会被拿去查利冲。
   */
  it('「诉讼 / 起诉 / 自诉」里的「诉」不当事例分隔符（不凭空造当事人）', () => {
    const EMPTY = { claimants: [], defendants: [], cause: '' }
    expect(parseProjectName('某某贸易有限公司_买卖合同纠纷一审、二审诉讼代理', CAUSES)).toEqual(EMPTY)
    expect(parseProjectName('某某集团行政诉讼专项服务', CAUSES)).toEqual(EMPTY)
    expect(parseProjectName('张三自诉李四故意伤害', CAUSES)).toEqual(EMPTY)
    // 真正成词的「诉」照旧切开
    const litigated = '甲商贸诉乙实业买卖合同纠纷' // privacy-allow 虚构案名
    expect(parseProjectName(litigated, CAUSES)).toEqual({
      claimants: ['甲商贸'],
      defendants: ['乙实业'],
      cause: '买卖合同纠纷',
    })
  })
})

describe('findPartySeparator', () => {
  it('跳过成词用法，只认单独成词的「诉」', () => {
    expect(findPartySeparator('甲诉乙')).toBe(1)
    expect(findPartySeparator('某某公司诉讼代理')).toBe(-1)
    expect(findPartySeparator('某某公司起诉某某')).toBe(-1)
    // 前面有成词用法、后面又有真的分隔符：取后面那个
    expect(findPartySeparator('诉讼代理：甲诉乙买卖合同纠纷')).toBe(6)
  })
})

describe('matchCauseFromTail', () => {
  it('多个候选时取最长匹配', () => {
    expect(matchCauseFromTail('苏某金融借款合同纠纷', ['借款合同纠纷', '金融借款合同纠纷'])).toEqual({
      cause: '金融借款合同纠纷',
      head: '苏某',
    })
  })
})

describe('activeFragment', () => {
  it('取光标前、最近一个分隔符之后的片段', () => {
    const text = '某市诉乙某买卖'
    expect(activeFragment(text, text.length)).toEqual({ start: 3, end: text.length, value: '乙某买卖' })
    expect(activeFragment('甲、乙某', 5)).toEqual({ start: 2, end: 5, value: '乙某' })
  })
})

describe('replaceFragment', () => {
  it('只替换当前片段，并在缺「诉」时自动补上', () => {
    const text = '某市百货有限公司'
    const frag = activeFragment(text, text.length)
    const out = replaceFragment(text, frag, '某市百货有限公司', CAUSES)
    expect(out.text).toBe('某市百货有限公司诉')
    expect(out.caret).toBe(out.text.length)
  })

  it('替换案由时不补「诉」', () => {
    const text = '甲诉乙买卖'
    const frag = activeFragment(text, text.length)
    const out = replaceFragment(text, frag, '买卖合同纠纷', CAUSES)
    expect(out.text).toBe('甲诉乙买卖合同纠纷')
  })
})
