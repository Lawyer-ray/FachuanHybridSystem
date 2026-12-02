/**
 * Bot 的阶段树 → 前端草稿。
 *
 * 三条边界必须守住：**新 key**（整树重写时别把上一版草稿的交付物按 key 接回来）、
 * **交付物一律是计划项**（模型说的"要交什么"是清单，不是磁盘上已有的文件）、
 * **层级收敛到 3 级**（超出直接丢，不让页面渲出表达不了的树）。
 */
import { describe, expect, it } from 'vitest'

import { parseDraftStages, stagesToDraft } from './phase-draft-from-stages'

describe('parseDraftStages：参数收窄', () => {
  it('合法树原样收下（含 children / deliverables）', () => {
    const got = parseDraftStages([
      { name: '尽职调查', acceptance: '报告定稿', deliverables: ['《清单》'], children: [{ name: '职工安置' }] },
    ])
    expect(got).toEqual([
      { name: '尽职调查', acceptance: '报告定稿', deliverables: ['《清单》'], children: [{ name: '职工安置' }] },
    ])
  })

  it('形状不对返回 null（不是"尽力猜一半"）', () => {
    expect(parseDraftStages('nope')).toBeNull()
    expect(parseDraftStages([{ acceptance: '没名字' }])).toBeNull()
    expect(parseDraftStages([{ name: '阶段', children: [{ acceptance: '子阶段没名字' }] }])).toBeNull()
  })

  it('非字符串的 deliverables 丢掉而不是整包拒收', () => {
    const got = parseDraftStages([{ name: '阶段', deliverables: ['《报告》', 3, null] }])
    expect(got?.[0]?.deliverables).toEqual(['《报告》'])
  })
})

describe('stagesToDraft：转成草稿', () => {
  it('每次都给新 key（同一份输入两次得到不同 key）', () => {
    const input = [{ name: '尽职调查' }]
    const a = stagesToDraft(input)
    const b = stagesToDraft(input)
    expect(a[0]!.key).not.toBe(b[0]!.key)
  })

  it('交付物是计划项，且自动补书名号、去掉空名', () => {
    const [node] = stagesToDraft([{ name: '尽调', deliverables: ['尽调报告', '《方案》', '   '] }])
    expect(node!.deliverables.map((d) => d.name)).toEqual(['《尽调报告》', '《方案》'])
    expect(node!.deliverables.every((d) => d.planned === true && d.state === 'todo' && !d.subpath)).toBe(true)
  })

  it('超过 3 级的部分被拍平（不让页面渲出表达不了的树）', () => {
    const deep = [{ name: '一级', children: [{ name: '二级', children: [{ name: '三级', children: [{ name: '四级' }] }] }] }]
    const [lv1] = stagesToDraft(deep)
    const lv2 = lv1!.folders[0]!
    const lv3 = lv2.folders[0]!
    expect(lv3.name).toBe('三级')
    expect(lv3.folders).toEqual([]) // 四级被丢
  })

  it('验收标准原样带上；名字去空白', () => {
    const [node] = stagesToDraft([{ name: '  方案设计  ', acceptance: ' 客户书面确认 ' }])
    expect(node!.name).toBe('方案设计')
    expect(node!.acceptance).toBe('客户书面确认')
  })
})
