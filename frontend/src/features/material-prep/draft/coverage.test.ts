/**
 * 覆盖对账（`draft/coverage.ts`）的单测。
 *
 * 锁的是实测里真出洞的几种情况：
 * - 段漏页（唯一会阻断归案的）；
 * - 页数不可信的源不能进分母（68MB 当 1 页会被算成全绿）；
 * - 老草稿整包没有 blocks 时是「没有坐标系」，不是「所有页无坐标」；
 * - md 缺省 / 全空白的段要能单独列出来。
 */
import { describe, expect, it } from 'vitest'

import type { BundleMat, DraftState, PositionedBlock, Segment } from '../types'
import { coverageOf } from './coverage'

function mat(pages: number, over: Partial<BundleMat> = {}): BundleMat {
  return { partIndex: 0, n: '样例证据.pdf', k: 'pdf', pages, ...over }
}

function refs(mi: number, ...pages: number[]): { mi: number; p: number }[] {
  return pages.map((p) => ({ mi, p }))
}

function seg(id: string, refsOfSeg: { mi: number; p: number }[], over: Partial<Segment> = {}): Segment {
  return { id, t: '', fn: `${id}.pdf`, refs: refsOfSeg, manual: false, md: `# ${id}`, ...over }
}

function block(page: number): PositionedBlock {
  return {
    page,
    type: 'text',
    text: '样例正文',
    rect: { x: 0, y: 0, w: 1, h: 1, approx: false, precision: 'exact' },
  }
}

function draftOf(mats: BundleMat[], segs: Segment[]): DraftState {
  return { mats, segs, infos: [] }
}

describe('coverageOf：漏页检测', () => {
  it('没被任何段引用的页进 missing，covered 只数覆盖到的页', () => {
    const report = coverageOf(draftOf([mat(5)], [seg('seg-1', refs(0, 1, 2, 4))]))
    expect(report.total).toBe(5)
    expect(report.covered).toBe(3)
    expect(report.missing).toEqual([
      { mi: 0, p: 3 },
      { mi: 0, p: 5 },
    ])
  })

  it('多段重复覆盖同一页只算一次', () => {
    const report = coverageOf(
      draftOf([mat(3)], [seg('seg-1', refs(0, 1, 2)), seg('seg-2', refs(0, 2, 3))]),
    )
    expect(report.covered).toBe(3)
    expect(report.missing).toEqual([])
  })

  it('跨源各自从 1 开始编页，missing 带 mi 不串号', () => {
    const report = coverageOf(
      draftOf([mat(2), mat(2)], [seg('seg-1', refs(0, 1)), seg('seg-2', refs(1, 1, 2))]),
    )
    expect(report.missing).toEqual([{ mi: 0, p: 2 }])
  })

  it('超出总页数的 ref 是坏数据，不冒充覆盖也不进 missing', () => {
    const report = coverageOf(draftOf([mat(2)], [seg('seg-1', refs(0, 1, 2, 9))]))
    expect(report.covered).toBe(2)
    expect(report.missing).toEqual([])
  })
})

describe('coverageOf：页数不可信的源不进分母', () => {
  it('pagesUnknown 的源不进 total，只进 unknownSources', () => {
    const report = coverageOf(draftOf([mat(1, { pagesUnknown: true })], [seg('seg-1', refs(0, 1))]))
    expect(report.total).toBe(0)
    expect(report.covered).toBe(0)
    expect(report.missing).toEqual([])
    expect(report.unknownSources).toEqual([0])
  })

  it('pages<=0 与 pagesUnknown 同口径', () => {
    const report = coverageOf(draftOf([mat(0), mat(9)], [seg('seg-1', refs(1, 9))]))
    expect(report.total).toBe(9)
    expect(report.covered).toBe(1)
    expect(report.missing).toHaveLength(8)
    expect(report.unknownSources).toEqual([0])
  })

  it('refs 指向不存在的源：不进分母，但要出现在 unknownSources', () => {
    const report = coverageOf(
      draftOf([mat(2)], [seg('seg-1', [...refs(0, 1, 2), ...refs(3, 1)])]),
    )
    expect(report.total).toBe(2)
    expect(report.covered).toBe(2)
    expect(report.unknownSources).toEqual([3])
  })
})

describe('coverageOf：坐标覆盖', () => {
  it('没有 blocks 的段覆盖的页进 noBbox；同页只要有一个带 blocks 的段就不报', () => {
    const report = coverageOf(
      draftOf(
        [mat(4)],
        [
          seg('seg-1', refs(0, 1, 2), { blocks: [block(1), block(2)] }),
          seg('seg-2', refs(0, 2, 3)),
        ],
      ),
    )
    expect(report.bboxDataMissing).toBe(false)
    expect(report.noBbox).toEqual([{ mi: 0, p: 3 }])
  })

  it('老草稿：所有段都没有 blocks → bboxDataMissing 为真且 noBbox 为空', () => {
    const report = coverageOf(
      draftOf([mat(3)], [seg('seg-1', refs(0, 1, 2, 3), { md: undefined })]),
    )
    expect(report.bboxDataMissing).toBe(true)
    expect(report.noBbox).toEqual([])
  })

  it('没有任何段（空草稿）也按「没有坐标系」处理', () => {
    const report = coverageOf(draftOf([mat(2)], []))
    expect(report.bboxDataMissing).toBe(true)
    expect(report.noBbox).toEqual([])
    expect(report.emptyMdSegs).toEqual([])
  })
})

describe('coverageOf：正文空洞', () => {
  it('md 缺省或全空白的段进 emptyMdSegs（按段序，用稳定 id）', () => {
    const report = coverageOf(
      draftOf(
        [mat(3)],
        [
          seg('seg-1', refs(0, 1), { md: undefined }),
          seg('seg-2', refs(0, 2), { md: '   \n\t' }),
          seg('seg-3', refs(0, 3), { md: '正文' }),
        ],
      ),
    )
    expect(report.emptyMdSegs).toEqual(['seg-1', 'seg-2'])
  })

  it('漏页 / 无坐标 / 空正文可以同时出现在一份报告里', () => {
    const report = coverageOf(
      draftOf(
        [mat(4), mat(2, { pagesUnknown: true })],
        [
          seg('seg-1', refs(0, 1), { md: '' }),
          seg('seg-2', refs(0, 2), { blocks: [block(2)] }),
          seg('seg-3', refs(1, 1)),
        ],
      ),
    )
    expect(report.total).toBe(4)
    expect(report.covered).toBe(2)
    expect(report.missing).toEqual([
      { mi: 0, p: 3 },
      { mi: 0, p: 4 },
    ])
    expect(report.noBbox).toEqual([
      { mi: 0, p: 1 },
      { mi: 1, p: 1 },
    ])
    expect(report.emptyMdSegs).toEqual(['seg-1'])
    expect(report.unknownSources).toEqual([1])
    expect(report.bboxDataMissing).toBe(false)
  })
})
