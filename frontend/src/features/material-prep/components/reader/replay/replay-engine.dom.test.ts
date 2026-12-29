// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { DraftState } from '../../../types'
import { findPageCard, followScrollToElement, pageNormPoint, rectBoxOf } from './replay-dom'
import { emitMilestoneEffects, evaluateReplayFrame, type ReplayRuntimeState } from './replay-frame'
import { compileReplayScript } from './replay-script'
import { ReplaySoundEngine } from './replay-sound'
import type { StageProjectile, StageShockwave } from './ReplayStageOverlay'

function createFakeAudioContext(withPanner = true) {
  const param = () => ({
    value: 0,
    setValueAtTime: vi.fn(),
    linearRampToValueAtTime: vi.fn(),
    exponentialRampToValueAtTime: vi.fn(),
    setTargetAtTime: vi.fn(),
  })
  const node = () => ({
    connect: vi.fn(),
    start: vi.fn(),
    stop: vi.fn(),
    type: 'sine',
    frequency: param(),
    Q: param(),
    gain: param(),
    pan: param(),
    threshold: param(),
    knee: param(),
    ratio: param(),
    attack: param(),
    release: param(),
    buffer: null as unknown,
  })
  return {
    state: 'suspended' as AudioContextState,
    sampleRate: 8000,
    currentTime: 1.0,
    destination: {},
    resume: vi.fn().mockResolvedValue(undefined),
    close: vi.fn().mockResolvedValue(undefined),
    createBiquadFilter: vi.fn(() => node()),
    createDynamicsCompressor: vi.fn(() => node()),
    createGain: vi.fn(() => node()),
    createConvolver: vi.fn(() => node()),
    createOscillator: vi.fn(() => node()),
    createBufferSource: vi.fn(() => node()),
    createBuffer: vi.fn((ch: number, len: number) => ({
      getChannelData: () => new Float32Array(len),
      numberOfChannels: ch,
    })),
    ...(withPanner ? { createStereoPanner: vi.fn(() => node()) } : {}),
  }
}

function makeRuntime(overrides?: Partial<ReplayRuntimeState>): ReplayRuntimeState {
  return {
    t: 0,
    lastTs: 0,
    paused: false,
    speed: 0.5,
    autoFollow: true,
    hudOpen: false,
    bootedSlots: 0,
    lastScannedPageKey: '',
    lastScanCount: 0,
    lastDisIdx: -1,
    lastCutCount: 0,
    lastPartyCount: 0,
    lastWholeConfirmed: false,
    preCutIdx: -1,
    weldPlayed: false,
    finalePlayed: false,
    userWheelUntil: 0,
    ...overrides,
  }
}

function makeDraft(hasCuts = true): DraftState {
  const baseSegs = hasCuts
    ? [
        {
          id: 's1',
          t: 'contract',
          fn: '卷一',
          refs: [{ mi: 0, p: 1 }],
          manual: false,
          md: '正文一',
          splitRef: { jobId: 'j1', pk: 1 },
          blocks: [
            { page: 1, type: 'text' as const, text: '块一', rect: { x: 0.1, y: 0.2, w: 0.3, h: 0.08, approx: false, precision: 'exact' as const } },
            { page: 1, type: 'text' as const, text: '块二', rect: { x: 0.1, y: 0.4, w: 0.3, h: 0.08, approx: false, precision: 'exact' as const } },
          ],
        },
        {
          id: 's2',
          t: 'license',
          fn: '卷二',
          refs: [{ mi: 0, p: 2 }],
          manual: false,
          md: '正文二',
          splitRef: { jobId: 'j1', pk: 2 },
        },
        {
          id: 's3',
          t: 'appendix',
          fn: '卷三',
          refs: [{ mi: 0, p: 3 }],
          manual: false,
          md: '正文三',
          splitRef: { jobId: 'j1', pk: 3 },
        },
      ]
    : [
        {
          id: 's1',
          t: 'contract',
          fn: '整卷合同',
          refs: [
            { mi: 0, p: 1 },
            { mi: 0, p: 2 },
          ],
          manual: false,
          md: '完整正文',
          splitRef: { jobId: 'j1', pk: 1 },
        },
      ]
  return {
    mats: [{ partIndex: 0, n: 'test.pdf', k: 'pdf', pages: hasCuts ? 3 : 2 }],
    segs: baseSegs,
    infos: [{ k: '委托人', v: '甲方公司', src: '自动识别', srcRef: { mi: 0, p: 1 } }],
    engineDisagreements: hasCuts
      ? [
          {
            page_no: 1,
            kind: 'line',
            severity: 'high',
            anchor_hit: true,
            similarity: 0.5,
            context: '分歧行',
            variants: [
              { engine: 'mineru', text: 'A' },
              { engine: 'paddleocr_vl', text: 'B' },
            ],
          },
        ]
      : [],
  }
}

describe('replay-dom helpers', () => {
  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('computes rects, finds page cards, and auto-follows scroll within safe zone', () => {
    expect(rectBoxOf(null).valid).toBe(false)

    const card = document.createElement('div')
    card.setAttribute('data-mi', '0')
    card.setAttribute('data-p', '1')
    card.getBoundingClientRect = () => ({ left: 100, top: 600, right: 300, bottom: 800, width: 200, height: 200, x: 100, y: 600, toJSON: () => ({}) })
    document.body.appendChild(card)

    expect(findPageCard({ mi: 0, p: 1 })).toBe(card)
    expect(rectBoxOf(card)).toMatchObject({ x: 200, y: 700, w: 200, h: 200, valid: true })
    expect(pageNormPoint({ mi: 0, p: 1 }, 0.5, 0.5)).toEqual({ x: 200, y: 700 })

    const wrap = document.createElement('div')
    Object.defineProperty(wrap, 'scrollHeight', { value: 2000 })
    Object.defineProperty(wrap, 'clientHeight', { value: 600 })
    wrap.scrollTop = 0
    wrap.getBoundingClientRect = () => ({ left: 0, top: 0, right: 800, bottom: 600, width: 800, height: 600, x: 0, y: 0, toJSON: () => ({}) })

    followScrollToElement(wrap, card, false)
    expect(wrap.scrollTop).toBeGreaterThan(0)
    const prev = wrap.scrollTop
    followScrollToElement(wrap, card, true)
    expect(wrap.scrollTop).toBeGreaterThan(prev)
    followScrollToElement(null, card, false)
  })
})

describe('ReplaySoundEngine', () => {
  const origAudioContext = window.AudioContext

  beforeEach(() => {
    vi.useFakeTimers()
  })

  afterEach(() => {
    vi.useRealTimers()
    window.AudioContext = origAudioContext
  })

  it('synthesizes all SFX and steps through cyber and workshop BGM sequencers cleanly', () => {
    const fakeCtx = createFakeAudioContext(true)
    window.AudioContext = vi.fn(function () {
      return fakeCtx
    }) as unknown as typeof AudioContext

    const sound = new ReplaySoundEngine()
    sound.setVolume(1.2)
    sound.rewindSweep()
    sound.dockBootPing(0, 4)
    sound.dockBootPing(3, 4)
    sound.pageScanGlide(1)
    sound.boxLockTick(2, 1)
    sound.divergenceLock(0)
    sound.plasmaPreCharge()
    sound.plasmaSlice(1)
    sound.weldConfirm()
    sound.provenanceHandshake()
    sound.finaleChord()

    expect(fakeCtx.createOscillator).toHaveBeenCalled()
    expect(fakeCtx.createBufferSource).toHaveBeenCalled()
    expect(fakeCtx.createStereoPanner).toHaveBeenCalled()

    // Drive cyber BGM across multiple intensities and chord steps
    sound.setBgmIntensity(3)
    sound.setBgmStyle('cyber', true)
    for (let i = 0; i < 10; i++) {
      fakeCtx.currentTime += 0.17
      vi.advanceTimersByTime(40)
    }

    // Switch to workshop BGM
    sound.setBgmIntensity(2)
    sound.setBgmStyle('workshop', true)
    for (let i = 0; i < 10; i++) {
      fakeCtx.currentTime += 0.15
      vi.advanceTimersByTime(40)
    }

    sound.setBgmStyle('off', true)
    sound.setEnabled(false)
    sound.rewindSweep()
    sound.dispose()
    expect(fakeCtx.close).toHaveBeenCalledTimes(1)
  })

  it('handles missing StereoPanner and missing AudioContext gracefully', () => {
    const noPannerCtx = createFakeAudioContext(false)
    window.AudioContext = vi.fn(function () {
      return noPannerCtx
    }) as unknown as typeof AudioContext
    const s1 = new ReplaySoundEngine()
    s1.pageScanGlide(2)
    s1.dispose()

    window.AudioContext = undefined as unknown as typeof AudioContext
    const s2 = new ReplaySoundEngine()
    expect(() => s2.rewindSweep()).not.toThrow()
    s2.dispose()
  })
})

describe('replay-frame evaluation and milestone effects', () => {
  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('evaluates all 4 acts and emits milestone effects for multi-cut and unsplit packs', () => {
    const card = document.createElement('div')
    card.setAttribute('data-mi', '0')
    card.setAttribute('data-p', '1')
    card.getBoundingClientRect = () => ({ left: 100, top: 120, right: 320, bottom: 420, width: 220, height: 300, x: 100, y: 120, toJSON: () => ({}) })
    document.body.appendChild(card)

    const sound = new ReplaySoundEngine()
    const spyDock = vi.spyOn(sound, 'dockBootPing').mockImplementation(() => {})
    const spyPre = vi.spyOn(sound, 'plasmaPreCharge').mockImplementation(() => {})
    const spyGlide = vi.spyOn(sound, 'pageScanGlide').mockImplementation(() => {})
    const spyTick = vi.spyOn(sound, 'boxLockTick').mockImplementation(() => {})
    const spyDiv = vi.spyOn(sound, 'divergenceLock').mockImplementation(() => {})
    const spySlice = vi.spyOn(sound, 'plasmaSlice').mockImplementation(() => {})
    const spyWeld = vi.spyOn(sound, 'weldConfirm').mockImplementation(() => {})
    const spyParty = vi.spyOn(sound, 'provenanceHandshake').mockImplementation(() => {})

    const script = compileReplayScript(makeDraft(true), null)
    const rt = makeRuntime()

    const act1 = evaluateReplayFrame({ t: 0.08, now: 100, script, slotCount: 4, flowWrapEl: null, rt, sound })
    expect(act1.activeActIdx).toBe(0)
    expect(spyDock).toHaveBeenCalled()

    const act2 = evaluateReplayFrame({ t: 0.25, now: 200, script, slotCount: 4, flowWrapEl: null, rt, sound })
    expect(act2.activeActIdx).toBe(1)
    expect(act2.targets.size).toBeGreaterThan(0)

    const act3 = evaluateReplayFrame({ t: 0.6, now: 300, script, slotCount: 4, flowWrapEl: null, rt, sound })
    expect(act3.activeActIdx).toBe(2)
    expect(act3.callout).not.toBeNull()

    const act4Cut = evaluateReplayFrame({ t: 0.78, now: 400, script, slotCount: 4, flowWrapEl: null, rt, sound })
    expect(act4Cut.activeActIdx).toBe(3)
    expect(act4Cut.milestone.cutCount).toBeGreaterThan(0)
    // Pre-charge near end of first cut
    evaluateReplayFrame({ t: 0.79, now: 410, script, slotCount: 4, flowWrapEl: null, rt, sound })
    expect(spyPre).toHaveBeenCalled()

    const act4Party = evaluateReplayFrame({ t: 0.91, now: 500, script, slotCount: 4, flowWrapEl: null, rt, sound })
    expect(act4Party.milestone.partyCount).toBe(1)

    const finale = evaluateReplayFrame({ t: 0.98, now: 600, script, slotCount: 4, flowWrapEl: null, rt, sound })
    expect(finale.activeDockKeys).toEqual([])

    // Unsplit whole-document branch
    const wholeScript = compileReplayScript(makeDraft(false), null)
    const wholeEv = evaluateReplayFrame({ t: 0.82, now: 700, script: wholeScript, slotCount: 3, flowWrapEl: null, rt: makeRuntime(), sound })
    expect(wholeEv.stepDesc).toContain('连页核验官')

    // Milestone effects
    const projectiles: StageProjectile[] = []
    const shockwaves: StageShockwave[] = []
    const rtFx = makeRuntime()
    emitMilestoneEffects({
      t: 0.2,
      next: { scanCount: 1, disagreeStationIdx: -1, cutCount: 0, partyCount: 0, wholeConfirmed: false },
      rt: rtFx,
      script,
      sound,
      projectiles,
      shockwaves,
    })
    rtFx.lastScanCount = 1
    emitMilestoneEffects({
      t: 0.25,
      next: { scanCount: 2, disagreeStationIdx: 0, cutCount: 1, partyCount: 1, wholeConfirmed: true },
      rt: rtFx,
      script,
      sound,
      projectiles,
      shockwaves,
    })
    expect(spyGlide).toHaveBeenCalledTimes(1)
    expect(spyTick).toHaveBeenCalledTimes(1)
    expect(spyDiv).toHaveBeenCalledTimes(1)
    expect(spySlice).toHaveBeenCalledTimes(1)
    expect(spyWeld).toHaveBeenCalledTimes(1)
    expect(spyParty).toHaveBeenCalledTimes(1)
    expect(projectiles.length).toBeGreaterThan(0)
    expect(shockwaves.length).toBeGreaterThan(0)
  })
})
