import { midPageCutsOf, readMidPageCuts } from './mid-page-cuts'

describe('readMidPageCuts：后端两条通路都读，缺字段不崩', () => {
  test('页级 pages[i].layout_signals.mid_page_cuts：页号取 pages[i].page_no', () => {
    const out = readMidPageCuts({
      pages: [
        { page_no: 7, layout_signals: { mid_page_cuts: [{ y: 620, title: '催收通知书', reason: '标题块 + 上方有正文' }] } },
      ],
    })
    expect(out).toEqual({ '7': [{ y: 620, title: '催收通知书', reason: '标题块 + 上方有正文' }] })
  })

  test('pages[i] 没有 page_no 时按数组下标推页号（1 起）', () => {
    const out = readMidPageCuts({
      pages: [{ layout_signals: null }, { layout_signals: { mid_page_cuts: [{ y: 800 }] } }],
    })
    // 第二条没有 title/reason：位置本身是事实，不能因为说不清依据就整条吞掉
    expect(out).toEqual({ '2': [{ y: 800 }] })
  })

  test('段级 segments[i].cut_candidates：用它自带的 page_no', () => {
    const out = readMidPageCuts({
      segments: [{ page_start: 3, cut_candidates: [{ page_no: 4, y: 910, title: '还款计划' }] }],
    })
    expect(out).toEqual({ '4': [{ page_no: 4, y: 910, title: '还款计划' }] })
  })

  test('段级候选缺 page_no 时退回该段的首页', () => {
    const out = readMidPageCuts({ segments: [{ page_start: 5, cut_candidates: [{ y: 700 }] }] })
    expect(out).toEqual({ '5': [{ y: 700 }] })
  })

  test('y 越界（千分比 0–1000 之外）整条丢弃，不夹到边界画假切点', () => {
    const out = readMidPageCuts({
      pages: [{ page_no: 1, layout_signals: { mid_page_cuts: [{ y: -20 }, { y: 1200 }, { y: 0 }, { y: 1000 }] } }],
    })
    expect(out).toEqual({ '1': [{ y: 0 }, { y: 1000 }] })
  })

  test('两条通路给的同一处切点只留一条（同页同 y 去重）', () => {
    const out = readMidPageCuts({
      pages: [{ page_no: 2, layout_signals: { mid_page_cuts: [{ y: 640, title: '起诉状' }] } }],
      segments: [{ page_start: 2, cut_candidates: [{ page_no: 2, y: 640, title: '起诉状' }] }],
    })
    expect(out).toEqual({ '2': [{ y: 640, title: '起诉状' }] })
  })

  test('同页多条按 y 升序，标签顺序与页面上看到的一致', () => {
    const out = readMidPageCuts({
      pages: [{ page_no: 1, layout_signals: { mid_page_cuts: [{ y: 900 }, { y: 600 }] } }],
    })
    expect(out?.['1']?.map((cut) => cut.y)).toEqual([600, 900])
  })

  test('旧任务（没有 pages / cut_candidates）返回 null：调用方据此不写草稿', () => {
    expect(readMidPageCuts({})).toBeNull()
    expect(readMidPageCuts({ segments: [], pages: [] })).toBeNull()
    expect(readMidPageCuts({ pages: null, segments: [{ page_start: 1 }] })).toBeNull()
  })
})

describe('midPageCutsOf：按源取页，缺了就整块不画', () => {
  const byMi = { '0': { '3': [{ y: 700 }] } }

  test('命中该源该页时返回切点数组', () => {
    expect(midPageCutsOf(byMi, 0, 3)).toEqual([{ y: 700 }])
  })

  test('别的源同页号不算命中（第二份 PDF 的 P3 不能画到第一份的 P3 上）', () => {
    expect(midPageCutsOf(byMi, 1, 3)).toBeUndefined()
  })

  test('没有这一槽 / 缺键时返回 undefined（不是空数组）', () => {
    expect(midPageCutsOf(undefined, 0, 3)).toBeUndefined()
    expect(midPageCutsOf({ '0': {} }, 0, 3)).toBeUndefined()
  })
})
