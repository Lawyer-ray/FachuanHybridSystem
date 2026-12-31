import { describe, expect, it } from 'vitest'
import type { DraftState } from '../../../types'
import { replayGridLayout } from '../layout'
import { canReplayAutoSplit, compileReplayScript, projectDraftAt, resolveReplayEngines } from './index'

function makeSampleDraft(overrides?: Partial<DraftState>): DraftState {
  return {
    mats: [{ partIndex: 0, n: '样例材料包.pdf', k: 'pdf', pages: 4 }],
    segs: [
      {
        id: 's1',
        t: 'contract',
        fn: '土地所有权证',
        refs: [
          { mi: 0, p: 1 },
          { mi: 0, p: 2 },
        ],
        manual: false,
        md: '地契编号 12345 所有权人 甲方公司 详细正文内容用于测试切片展示',
        splitRef: { jobId: 'job-1', pk: 11 },
        blocks: [
          { page: 1, type: 'text', text: '地契编号 12345', rect: { x: 0.1, y: 0.2, w: 0.4, h: 0.06, approx: false, precision: 'exact' } },
          { page: 2, type: 'text', text: '甲方公司 租赁登记表', rect: { x: 0.1, y: 0.3, w: 0.5, h: 0.06, approx: false, precision: 'exact' } },
        ],
      },
      {
        id: 's2',
        t: 'license',
        fn: '公司注册证明',
        refs: [
          { mi: 0, p: 3 },
          { mi: 0, p: 4 },
        ],
        manual: false,
        md: '注册编号 REG-001 乙方机构 详细正文内容用于测试切片展示',
        splitRef: { jobId: 'job-1', pk: 12 },
        blocks: [{ page: 3, type: 'text', text: '注册编号 REG-001', rect: { x: 0.1, y: 0.4, w: 0.5, h: 0.06, approx: false, precision: 'exact' } }],
      },
      {
        id: 's3',
        t: 'appendix',
        fn: '附件清单',
        refs: [{ mi: 0, p: 4 }],
        manual: false,
        md: '附件说明正文',
        splitRef: { jobId: 'job-1', pk: 13 },
      },
    ],
    infos: [
      { k: '委托人', v: '甲方公司', src: '自动识别', srcRef: { mi: 0, p: 2 } },
      { k: '对方当事人', v: '乙方机构', src: '自动识别', srcRef: null },
      { k: '备注', v: '人工手写备注', src: '', srcRef: null },
    ],
    engineDisagreements: [
      {
        page_no: 1,
        kind: 'line',
        severity: 'high',
        anchor_hit: true,
        similarity: 0.5,
        context: '地契编号 12345',
        variants: [
          { engine: 'mineru', text: '地契编号 12345' },
          { engine: 'paddleocr_vl', text: '地契编号 1234B' },
        ],
      },
      {
        page_no: 2,
        kind: 'line',
        severity: 'medium',
        anchor_hit: false,
        similarity: 0.72,
        context: '租赁登记表',
        variants: [
          { engine: 'mineru', text: '租赁登记表' },
          { engine: 'paddleocr_vl', text: '租赁登记单' },
        ],
      },
    ],
    ...overrides,
  }
}

describe('material-prep replay script & projection', () => {
  it('gates replay behind auto-split artifacts', () => {
    expect(canReplayAutoSplit(null)).toBe(false)
    const rawDraft: DraftState = {
      mats: [{ partIndex: 0, n: 'raw.pdf', k: 'pdf', pages: 3 }],
      segs: [{ id: 'init-1', t: '', fn: 'raw.pdf', refs: [{ mi: 0, p: 1 }], manual: false }],
      infos: [],
    }
    expect(canReplayAutoSplit(rawDraft)).toBe(false)
    expect(canReplayAutoSplit(makeSampleDraft())).toBe(true)
    expect(
      canReplayAutoSplit({
        ...rawDraft,
        segs: [{ ...rawDraft.segs[0]!, md: '已识别正文' }],
      }),
    ).toBe(true)
  })

  it('resolves 1, 2, 3, 4, and custom engine formations dynamically', () => {
    const draft = makeSampleDraft()
    expect(
      resolveReplayEngines(draft, {
        status: 'completed',
        totalPages: 4,
        layoutMode: 'layout',
        cloudBackend: 'mineru',
        dualEngines: '',
      }).map((e) => e.key),
    ).toEqual(['mineru'])
    expect(
      resolveReplayEngines(draft, {
        status: 'completed',
        totalPages: 4,
        layoutMode: 'layout',
        cloudBackend: 'mineru',
        dualEngines: 'mineru,paddleocr_vl,textin',
      }).map((e) => e.key),
    ).toEqual(['mineru', 'paddleocr_vl', 'textin'])
    expect(
      resolveReplayEngines(
        makeSampleDraft({
          engineDisagreements: [],
          recognition: { engines: ['mineru', 'paddleocr_vl', 'textin', 'deepseek'] },
        }),
        null,
      ).map((e) => e.key),
    ).toEqual(['mineru', 'paddleocr_vl', 'textin', 'deepseek'])
    // Unknown engine key falls back safely to MinerU
    const custom = resolveReplayEngines(
      makeSampleDraft({
        engineDisagreements: [],
        recognition: { engines: ['custom_ocr' as unknown as 'mineru'] },
      }),
      null,
    )
    expect(custom.map((e) => e.key)).toEqual(['mineru'])
    // Empty metadata falls back to default MinerU
    expect(resolveReplayEngines(makeSampleDraft({ engineDisagreements: [] }), null).map((e) => e.key)).toEqual(['mineru'])
  })

  it('projects draft across rewind, mid-scan, mid-cut, and final states without mutating real draft', () => {
    const real = makeSampleDraft()
    const script = compileReplayScript(real, null)
    expect(script.hasCuts).toBe(true)
    expect(script.hasDisagreements).toBe(true)
    expect(script.partySteps.length).toBeGreaterThanOrEqual(1)

    const rewind = projectDraftAt(real, script, {
      scanCount: 0,
      disagreeStationIdx: -1,
      cutCount: 0,
      partyCount: 0,
      wholeConfirmed: false,
    })
    expect(rewind.segs).toHaveLength(1)
    expect(rewind.engineDisagreements).toEqual([])
    expect(rewind.infos.find((f) => f.k === '委托人')?.v).toBe('')
    expect(rewind.infos.find((f) => f.k === '备注')?.v).toBe('人工手写备注')
    expect(real.segs).toHaveLength(3)

    // Mid-scan and mid-cut produces confirmed segments + remaining bundle
    const mid = projectDraftAt(real, script, {
      scanCount: 1,
      disagreeStationIdx: 0,
      cutCount: 1,
      partyCount: 1,
      wholeConfirmed: false,
    })
    expect(mid.segs).toHaveLength(2)
    expect(mid.segs[1]?.id).toBe('replay-rem')
    expect(mid.engineDisagreements).toHaveLength(1)
    expect(mid.infos.find((f) => f.k === '委托人')?.v).toBe('甲方公司')

    // Final state restores all segments, disagreements, and parties
    const done = projectDraftAt(real, script, {
      scanCount: script.scanSteps.length,
      disagreeStationIdx: script.disagreeStations.length - 1,
      cutCount: script.cutSteps.length,
      partyCount: script.partySteps.length,
      wholeConfirmed: true,
    })
    expect(done.segs).toHaveLength(3)
    expect(done.engineDisagreements).toHaveLength(2)
    expect(done.infos.find((f) => f.k === '委托人')?.v).toBe('甲方公司')
  })

  it('adapts cleanly for single-page photo, unsplit whole-contract, and large 40-page dossiers', () => {
    const photoDraft = makeSampleDraft({
      mats: [{ partIndex: 0, n: 'photo.jpg', k: 'photo', pages: 1 }],
      segs: [{ id: 'p1', t: '', fn: '营业执照', refs: [{ mi: 0, p: 1 }], manual: false, md: '样例公司' }],
      engineDisagreements: [],
    })
    const photoScript = compileReplayScript(photoDraft, null)
    expect(photoScript.hasCuts).toBe(false)
    expect(photoScript.hasDisagreements).toBe(false)
    expect(photoScript.idealCols).toBe(1)

    const wholeUnconfirmed = projectDraftAt(photoDraft, photoScript, {
      scanCount: 1,
      disagreeStationIdx: -1,
      cutCount: 0,
      partyCount: 0,
      wholeConfirmed: false,
    })
    expect(wholeUnconfirmed.segs).toHaveLength(1)
    const wholeConfirmed = projectDraftAt(photoDraft, photoScript, {
      scanCount: 1,
      disagreeStationIdx: -1,
      cutCount: 0,
      partyCount: 0,
      wholeConfirmed: true,
    })
    expect(wholeConfirmed.segs[0]?.fn).toBe('营业执照')

    // Large 40-page dossier with 8 disagreements triggers keyframe sampling
    const refs = Array.from({ length: 40 }, (_, i) => ({ mi: 0, p: i + 1 }))
    const manyDis = Array.from({ length: 8 }, (_, i) => ({
      page_no: i * 4 + 1,
      kind: 'line' as const,
      severity: i % 2 === 0 ? ('high' as const) : ('medium' as const),
      anchor_hit: i === 0,
      similarity: 0.6,
      context: `第 ${i + 1} 处文本`,
      variants: [
        { engine: 'mineru' as const, text: `原文 ${i}` },
        { engine: 'paddleocr_vl' as const, text: `异文 ${i}` },
      ],
    }))
    const bigDraft = makeSampleDraft({
      mats: [{ partIndex: 0, n: '大卷宗.pdf', k: 'pdf', pages: 40 }],
      segs: [{ id: 'big', t: 'contract', fn: '完整合同', refs, manual: false, md: '长文档正文' }],
      engineDisagreements: manyDis,
    })
    const bigScript = compileReplayScript(bigDraft, null)
    expect(bigScript.totalPages).toBe(40)
    expect(bigScript.disagreeStations.length).toBeLessThanOrEqual(5)
    expect(bigScript.scanSteps.length).toBeLessThan(40)
  })

  it('computes compact small-page grid layout for replay across single and multi-page packs', () => {
    expect(replayGridLayout(760, 9)).toEqual({ nCols: 3, pageW: 240 })
    expect(replayGridLayout(520, 9)).toEqual({ nCols: 2, pageW: 240 })
    expect(replayGridLayout(760, 3)).toEqual({ nCols: 2, pageW: 240 })
    expect(replayGridLayout(760, 1)).toEqual({ nCols: 1, pageW: 320 })
  })
})
