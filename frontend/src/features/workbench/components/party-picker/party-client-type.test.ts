import { describe, expect, it } from 'vitest'

import { guessClientType } from './party-client-type'

/**
 * 只判「默认值」：法人 → legal、自然人 → natural。猜错不致命（旁边就是选择器），
 * 但猜错得很离谱会让人多按一次，所以把两类真实名字钉住。
 */
describe('guessClientType', () => {
  it('厂 / 公司 / 中心这类组织名 → 法人', () => {
    for (const name of ['某某塑料制品厂', '某某灯饰配件有限公司', '某某研究中心']) {
      expect(guessClientType(name)).toBe('legal')
    }
  })

  it('两三个字的人名 → 自然人', () => {
    for (const name of ['张三', '欧阳娜娜', '李四']) {
      expect(guessClientType(name)).toBe('natural')
    }
  })
})
