import { describe, expect, it } from 'vitest'
import type { DraftState } from '../../../types'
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
        md: '地契编号 12345 所有权人 甲方公司',
        splitRef: { jobId: 'job-1', pk: 11 },
        blocks: [
          { page: 1, type: 'text', text: '地契编号 12345', rect: { x: 0.1, y: 0.2, w: 0.4, h: 0.06, approx: false, precision: 'exact' } },
          { page: 2, type: 'text', text: '租赁登记表', rect: { x: 0.1, y: 0.3, w: 0.5, h: 0.06, approx: false, precision: 'exact' } },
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
        md: '注册编号 REG-001',
        splitRef: { jobId: 'job-1', pk: 12 },
        blocks: [{ page: 3, type: 'text', text: '注册编号 REG-001', rect: { x: 0.1, y: 0.4, w: 0.5, h: 0.06, approx: false, precision: 'exact' } }],
      },
    ],
    infos: [
      { k: '委托人', v: '甲方公司', src: '自动识别', srcRef: null },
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
  })

  it('resolves 1, 2, 3, and 4 engine formations dynamically', () => {
    const draft = makeSampleDraft()
    expect(resolveReplayEngines(draft, { status: 'completed', totalPages: 4, layoutMode: 'layout', cloudBackend: 'mineru', dualEngines: '' }).map((e) => e.key)).toEqual(['mineru'])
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
  })

  it('projects draft without mutating real draft and preserves manual info notes', () => {
    const real = makeSampleDraft()
    const script = compileReplayScript(real, null)
    expect(script.hasCuts).toBe(true)
    expect(script.hasDisagreements).toBe(true)
    expect(script.partySteps).toHaveLength(1)

    // Rewind state: collapses to 1 initial segment, hides auto-detected party, clears disagreements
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
    // Real draft remains untouched
    expect(real.segs).toHaveLength(2)
    expect(real.infos.find((f) => f.k === '委托人')?.v).toBe('甲方公司')

    // Final state restores all segments, disagreements, and parties
    const done = projectDraftAt(real, script, {
      scanCount: script.scanSteps.length,
      disagreeStationIdx: script.disagreeStations.length - 1,
      cutCount: script.cutSteps.length,
      partyCount: script.partySteps.length,
      wholeConfirmed: true,
    })
    expect(done.segs).toHaveLength(2)
    expect(done.engineDisagreements).toHaveLength(1)
    expect(done.infos.find((f) => f.k === '委托人')?.v).toBe('甲方公司')
  })

  it('adapts cleanly for single-page photo and whole-contract materials without cuts or disagreements', () => {
    const photoDraft = makeSampleDraft({
      mats: [{ partIndex: 0, n: 'photo.jpg', k: 'photo', pages: 1 }],
      segs: [{ id: 'p1', t: '', fn: '营业执照', refs: [{ mi: 0, p: 1 }], manual: false, md: '样例公司' }],
      engineDisagreements: [],
    })
    const script = compileReplayScript(photoDraft, null)
    expect(script.hasCuts).toBe(false)
    expect(script.hasDisagreements).toBe(false)
    expect(script.idealCols).toBe(1)
  })
})
