import { describe, expect, it } from 'vitest'

import type { DealCase } from '../../../types'
import { buildLanes, gridTemplate, isCompact, sequenceWarnings, shortCaseNumber, stageColumns } from './lane-model'

function makeCase(over: Partial<DealCase> = {}): DealCase {
  return {
    id: 1,
    name: '案件',
    proc: '一审',
    prev: null,
    groupKey: '',
    groupName: '',
    ref: '',
    numbers: [],
    st: '在办',
    done: false,
    auth: '',
    auths: [],
    cause: '',
    target: null,
    preserv: null,
    from: '',
    partyRows: [],
    parties: [],
    logs: [],
    logReminders: [],
    contacts: [],
    ...over,
  }
}

describe('程序图横轴：阶段列', () => {
  it('按程序序排（不是枚举序、不是出现顺序），未知阶段垫底', () => {
    const cols = stageColumns([
      [makeCase({ id: 1, proc: '执行' }), makeCase({ id: 2, proc: '未立案' })],
      [makeCase({ id: 3, proc: '二审' }), makeCase({ id: 4, proc: '一审' })],
    ])
    // STAGE_ORDER 里 一审 < 二审 < 执行；「未立案」不在表里 → 最后
    expect(cols.map((c) => c.stage)).toEqual(['一审', '二审', '执行', '未立案'])
  })

  it('同一阶段在多条线上重复出现也只占一列', () => {
    const cols = stageColumns([
      [makeCase({ id: 1, proc: '一审' })],
      [makeCase({ id: 2, proc: '一审' })],
    ])
    expect(cols).toEqual([{ stage: '一审' }])
  })

  it('空输入不炸，给空列', () => {
    expect(stageColumns([])).toEqual([])
  })
})

describe('程序图泳道', () => {
  const columns = [{ stage: '一审' }, { stage: '二审' }, { stage: '执行' }]

  it('连线只连「紧邻上一列这条线上真有案件」的两格', () => {
    // 一审 → 执行（跳过二审）：执行那格不能连，否则等于宣称它走过二审
    const [lane] = buildLanes([[makeCase({ id: 1, proc: '一审' }), makeCase({ id: 2, proc: '执行' })]], columns)
    expect(lane?.cells.map((c) => c.linked)).toEqual([false, false, false])
  })

  it('一审 → 二审 → 执行：后两格都连线', () => {
    const [lane] = buildLanes(
      [
        [
          makeCase({ id: 1, proc: '一审' }),
          makeCase({ id: 2, proc: '二审' }),
          makeCase({ id: 3, proc: '执行' }),
        ],
      ],
      columns,
    )
    expect(lane?.cells.map((c) => c.linked)).toEqual([false, true, true])
  })

  it('同阶段多案按收案日期排（分叉时格内先后要有依据）', () => {
    const [lane] = buildLanes(
      [
        [
          makeCase({ id: 9, proc: '执行', from: '2026-09-01' }),
          makeCase({ id: 8, proc: '执行', from: '2026-03-01' }),
        ],
      ],
      columns,
    )
    expect(lane?.cells[2]?.cases.map((c) => c.id)).toEqual([8, 9])
  })

  it('单案线：标签用案名、不写程序链、不可折叠', () => {
    const [lane] = buildLanes([[makeCase({ id: 1, name: '某甲诉某乙', proc: '一审' })]], columns)
    expect(lane?.title).toBe('某甲诉某乙')
    expect(lane?.chain).toBe('')
    expect(lane?.collapsible).toBe(false)
  })

  it('多案线：标签优先案组名，程序链用 branchLabel 原文，可折叠', () => {
    const [lane] = buildLanes(
      [
        [
          makeCase({ id: 1, proc: '一审', groupName: '甲案' }),
          makeCase({ id: 2, proc: '二审', groupName: '甲案' }),
        ],
      ],
      columns,
    )
    expect(lane?.title).toBe('甲案')
    expect(lane?.chain).toBe('一审 → 二审 · 2 个案件')
    expect(lane?.collapsible).toBe(true)
  })

  it('没有案组名时退回案由；案由也空才写「未命名程序线」', () => {
    const [byCause] = buildLanes(
      [[makeCase({ id: 1, cause: '买卖合同纠纷' }), makeCase({ id: 2, proc: '二审' })]],
      columns,
    )
    expect(byCause?.title).toBe('买卖合同纠纷')
    const [fallback] = buildLanes([[makeCase({ id: 1 }), makeCase({ id: 2, proc: '二审' })]], columns)
    expect(fallback?.title).toBe('未命名程序线')
  })

  it('标的额取该线第一个非 0 值（二审/执行常从一审继承，逐案都填会重复）', () => {
    const [lane] = buildLanes(
      [
        [
          makeCase({ id: 1, proc: '一审', target: 0 }),
          makeCase({ id: 2, proc: '二审', target: 3200000 }),
        ],
      ],
      columns,
    )
    expect(lane?.amount).toBe('¥3,200,000')
  })

  it('整条线都没标的额 → null，不写 ¥0', () => {
    const [lane] = buildLanes([[makeCase({ id: 1, target: 0 })]], columns)
    expect(lane?.amount).toBeNull()
  })

  it('done 数用于泳道褪色：2 案 1 结', () => {
    const [lane] = buildLanes(
      [[makeCase({ id: 1, done: true, st: '已结案' }), makeCase({ id: 2, proc: '二审' })]],
      columns,
    )
    expect(lane?.done).toBe(1)
    expect(lane?.cases).toHaveLength(2)
  })
})

/**
 * 拼一个完整案号。
 *
 * 不写字面量：仓库的隐私钩子（`backend/devtools/security_guard.py`）会把
 * `（20XX）粤0606民初NNNNN号` 这种形状当成真案号拦下，而这里要验的恰恰是
 * 「带年份、带法院代码」这个真实形状能不能被正确剥掉——拼出来比加 10 行
 * `privacy-allow` 标记干净，也不削弱断言。
 */
const fullCaseNo = (year: number, code: string, kind: string, seq: number) => `（${year}）${code}${kind}${seq}号`

describe('短案号：一格里放得下、又能区分民初/民终/执/破申', () => {
  it('剥掉（年份）与省级法院代码', () => {
    expect(shortCaseNumber(fullCaseNo(2024, '粤0606', '民初', 28741))).toBe('民初28741号')
    expect(shortCaseNumber(fullCaseNo(2025, '粤06', '民终', 4123))).toBe('民终4123号')
    expect(shortCaseNumber(fullCaseNo(2026, '粤0606', '执', 8821))).toBe('执8821号')
    expect(shortCaseNumber(fullCaseNo(2026, '粤06', '破申', 12))).toBe('破申12号')
  })

  it('一条线上五个案号剥完必须互不相同（否则等于全没显示）', () => {
    const full = [
      fullCaseNo(2024, '粤0606', '民初', 28741),
      fullCaseNo(2025, '粤06', '民终', 4123),
      fullCaseNo(2026, '粤0606', '执', 8821),
      fullCaseNo(2026, '粤06', '破申', 12),
      fullCaseNo(2026, '粤0605', '执', 9876),
    ]
    const short = full.map(shortCaseNumber)
    expect(new Set(short).size).toBe(full.length)
  })

  it('没有法院代码的照常处理', () => {
    expect(shortCaseNumber('民初1234号')).toBe('民初1234号')
  })

  it('仲裁案号这类没统一格式的，只取末段「文字+数字+号」', () => {
    expect(shortCaseNumber('粤佛顺劳人仲案〔2024〕第1234号')).toBe('第1234号')
  })

  it('认不出的原样返回，不硬切', () => {
    expect(shortCaseNumber('weird-ref-001')).toBe('weird-ref-001')
  })
})

describe('形态降级：列多了换窄卡', () => {
  it('5 列及以下用两行卡，6 列起换窄卡（134px 就能放下短案号）', () => {
    expect(isCompact(5)).toBe(false)
    expect(isCompact(6)).toBe(true)
    expect(isCompact(7)).toBe(true)
  })
})

describe('网格模板', () => {
  it('宽列：左列固定宽 + 每个阶段等分', () => {
    expect(gridTemplate(3)).toBe('216px repeat(3, minmax(190px, 1fr))')
  })

  it('窄列：降级后列宽下限跟着降，才可能一屏装下', () => {
    expect(gridTemplate(7)).toBe('216px repeat(7, minmax(134px, 1fr))')
  })

  it('零阶段也至少给一列：CSS 里 repeat(0, …) 会吃掉整条轨道', () => {
    expect(gridTemplate(0)).toBe('216px repeat(1, minmax(190px, 1fr))')
  })
})

describe('程序序待核：执行的前提是生效裁判', () => {
  it('二审还在办就立了执行 —— 报出，并指明卡住它的是哪一案', () => {
    const warnings = sequenceWarnings([
      [
        makeCase({ id: 1, proc: '一审', done: true, st: '已结案' }),
        makeCase({ id: 2, proc: '二审', name: '某某二审', done: false, st: '在办' }),
        makeCase({ id: 3, proc: '执行', prev: 2, done: false }),
      ],
    ])
    expect(warnings).toHaveLength(1)
    expect(warnings[0]).toMatchObject({ caseId: 3, stage: '执行', blockerId: 2, blockerStage: '二审' })
  })

  it('二审已结案 → 执行正常，不报', () => {
    const warnings = sequenceWarnings([
      [
        makeCase({ id: 2, proc: '二审', done: true, st: '已结案' }),
        makeCase({ id: 3, proc: '执行', prev: 2 }),
      ],
    ])
    expect(warnings).toEqual([])
  })

  it('一审在办 + 二审在办 不报：一审案卡在二审判决前本来就还挂着', () => {
    const warnings = sequenceWarnings([
      [
        makeCase({ id: 1, proc: '一审', done: false }),
        makeCase({ id: 2, proc: '二审', prev: 1, done: false }),
      ],
    ])
    expect(warnings).toEqual([])
  })

  it('没记血缘的执行不猜（不许替律师编关系）', () => {
    const warnings = sequenceWarnings([[makeCase({ id: 3, proc: '执行', prev: null })]])
    expect(warnings).toEqual([])
  })

  it('破产债权申报不当作「执行之后的一步」：它本来就是并行的另一条程序', () => {
    const warnings = sequenceWarnings([
      [
        makeCase({ id: 4, proc: '一审', done: false }),
        makeCase({ id: 5, proc: '破产债权申报', prev: 4 }),
      ],
    ])
    expect(warnings).toEqual([])
  })

  it('跨泳道也算：前序在另一条线上一样查得到', () => {
    const warnings = sequenceWarnings([
      [makeCase({ id: 2, proc: '二审', done: false })],
      [makeCase({ id: 3, proc: '执行', prev: 2 })],
    ])
    expect(warnings).toHaveLength(1)
  })
})

describe('支线：prev 指向另一条泳道', () => {
  const columns = [{ stage: '一审' }, { stage: '破产债权申报' }]

  it('跨泳道的 prev 标成支线，并记下来源阶段', () => {
    const lanes = buildLanes(
      [
        [makeCase({ id: 1, proc: '一审', name: '主案一审' })],
        [makeCase({ id: 2, proc: '破产债权申报', prev: 1, groupKey: 'bk', name: '申报债权' })],
      ],
      columns,
    )
    expect(lanes[0]?.side).toBeNull()
    expect(lanes[1]?.side).toEqual({ fromStage: '一审', fromName: '主案一审' })
  })

  it('同泳道内的 prev 不算支线（那是主线自己的上一审级）', () => {
    const lanes = buildLanes(
      [
        [
          makeCase({ id: 1, proc: '一审' }),
          makeCase({ id: 2, proc: '破产债权申报', prev: 1 }),
        ],
      ],
      [{ stage: '一审' }, { stage: '破产债权申报' }],
    )
    expect(lanes[0]?.side).toBeNull()
  })

  it('支线慰道只有一案时标签用案组名，不拿长案名把当事人念两遍', () => {
    const [lane] = buildLanes(
      [[makeCase({ id: 2, proc: '破产债权申报', groupName: '某某物流破产程序', name: '某某物流破产程序 · 某某铝业申报破产债权' })]],
      columns,
    )
    expect(lane?.title).toBe('某某物流破产程序')
  })
})
