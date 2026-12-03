/**
 * 过场卡数据表（`cards.ts`）的纪律测试（node 环境，纯数据）。
 *
 * 这里锁的不是"渲染得对不对"，而是**数据本身不许破的那几条约定**——文案一改就没人复查了：
 *
 * 1. **`actId` 必须挂在 `acts.ts` 真有的那一幕上，且顺序与幕序一致**：
 *    卡是按幕取的（`cardForAct(act.id)`），幕 id 写错不会报错，只会让那一幕"没有卡"——
 *    现场表现是「按了 ▶ 直接开演」，而台上没人会去看控制台；
 * 2. **`headline` 每行 ≤ 12 个字符**：`ActCard` 的字号按 68px / 左栅 840px 定的，
 *    一行只放得下 12 个汉字。第 2 幕原写到 13 字，浏览器自己折成「……各 / 打一遍」，
 *    数据里写好的 `\n` 白写了——所以这条在这里按字符数守；
 * 3. **`before` / `after` 各 ≤ 18 字**（接口注释里的硬约束）：一行一苦一解，不是提纲；
 * 4. **六个 `art` 键必须都被用到**：画了没人看的图就是死代码，而"少画一张"会让卡上
 *    只有文字、看着像 PPT；
 * 5. **`eyebrow` 里的幕序与它在表里的位置一致**：幕次导航与过场卡各写一份"第几幕"，
 *    错位现场立刻看得见。
 *
 * 另：`cardForAct` 没登记时返回 `null`（= 照今天的方式直接开演），不是抛错、也不是
 * 拿最后一张卡兜底。
 */
import { describe, expect, it } from 'vitest'

import { ACTS } from './acts'
import { ACT_CARDS, cardForAct, type ActCardArtKey } from './cards'

/** `ActCardArt.tsx` 里实现的六个插图键（新增键必须同时补图与这里） */
const ART_KEYS: readonly ActCardArtKey[] = [
  'paper-stack',
  'repeat-typing',
  'returned-check',
  'sms-copy',
  'empty-archive',
  'deadline-calendar',
]

const ACT_NO_IN_CHINESE = ['第一幕', '第二幕', '第三幕', '第四幕', '第五幕', '第六幕'] as const

describe('cardForAct：按幕取卡', () => {
  it('登记过的幕返回表里那一张（同一份数据，不是副本）', () => {
    expect(cardForAct('archive')).toBe(ACT_CARDS.find((card) => card.actId === 'archive'))
  })

  it('没登记返回 null（= 照今天的方式直接开演，不抛错、也不拿别的卡顶替）', () => {
    expect(cardForAct('not-an-act')).toBeNull()
    expect(cardForAct('')).toBeNull()
  })
})

describe('注册表纪律', () => {
  it('每张卡都挂在真实存在的幕上（actId 就是 acts.ts 的 Act.id），且不重复', () => {
    const actIds = ACTS.map((act) => act.id)
    for (const card of ACT_CARDS) {
      expect(actIds, `${card.actId} 在 acts.ts 里没有这一幕，这张卡永远取不到`).toContain(card.actId)
    }
    expect(new Set(ACT_CARDS.map((card) => card.actId)).size).toBe(ACT_CARDS.length)
  })

  it('顺序与幕序一致（读数据的人不用来回跳）', () => {
    const actIds = ACTS.map((act) => act.id)
    const positions = ACT_CARDS.map((card) => actIds.indexOf(card.actId))
    expect(positions).toEqual([...positions].sort((a, b) => a - b))
  })

  it('eyebrow 里的幕序与它在表里的位置一致', () => {
    ACT_CARDS.forEach((card, index) => {
      expect(card.eyebrow.startsWith(`${ACT_NO_IN_CHINESE[index]} · `), `第 ${index + 1} 张卡的幕序写错：${card.eyebrow}`).toBe(
        true,
      )
    })
  })

  it('headline 每行 ≤ 12 个字符（68px 的字号只放得下 12 个汉字，多一个浏览器就自己折行）', () => {
    for (const card of ACT_CARDS) {
      for (const line of card.headline.split('\n')) {
        expect([...line].length, `${card.actId} 这行超宽，投影上会被浏览器重新折行：${line}`).toBeLessThanOrEqual(12)
      }
    }
  })

  it('before / after 各 ≤ 18 字（一苦一解就两行，第三行就成了 PPT 提纲）', () => {
    for (const card of ACT_CARDS) {
      expect([...card.contrast.before].length, `${card.actId} 的 before 太长：${card.contrast.before}`).toBeLessThanOrEqual(18)
      expect([...card.contrast.after].length, `${card.actId} 的 after 太长：${card.contrast.after}`).toBeLessThanOrEqual(18)
    }
  })

  it('六个 art 键一个不少、也没有第七个（少用的那张=画了没人看，新键=没实现的图）', () => {
    const used = ACT_CARDS.map((card) => card.art)
    expect([...new Set(used)].sort()).toEqual([...ART_KEYS].sort())
  })

  it('hint 与 eyebrow 都非空（右上角走法提示、左上角幕序都是现场指路的字）', () => {
    for (const card of ACT_CARDS) {
      expect(card.hint.trim(), `${card.actId} 少了右上角的走法提示`).not.toBe('')
      expect(card.eyebrow.trim(), `${card.actId} 少了幕序`).not.toBe('')
    }
  })
})
