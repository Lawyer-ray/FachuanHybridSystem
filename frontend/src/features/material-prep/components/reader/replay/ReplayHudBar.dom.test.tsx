// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, render, renderHook, screen } from '@testing-library/react'
import type { DraftState } from '../../../types'
import { ReplayDock } from './ReplayDock'
import { ReplayHudBar } from './ReplayHudBar'
import { ReplayStageOverlay, type ActiveBotTarget, type StageProjectile, type StageShockwave } from './ReplayStageOverlay'
import type { ReplayScript } from './replay-script'
import { useReplayDirector } from './use-replay-director'

vi.mock('../use-run-info', () => ({
  useRunInfo: () => ({
    status: 'completed',
    totalPages: 4,
    layoutMode: 'layout',
    cloudBackend: 'mineru',
    dualEngines: 'mineru,paddleocr_vl',
  }),
}))

const MOCK_SCRIPT: ReplayScript = {
  totalPages: 9,
  totalChars: 1557,
  totalDisagreements: 12,
  isPdfPack: true,
  hasCuts: true,
  hasDisagreements: true,
  engines: [
    { key: 'mineru', label: 'MinerU', callsign: 'MinerU 主擎', color: '#16a34a', dashed: false, dualCapable: true },
    { key: 'paddleocr_vl', label: 'VL', callsign: 'VL 视觉', color: '#f59e0b', dashed: true, dualCapable: true },
  ],
  scanSteps: [],
  disagreeStations: [],
  cutSteps: [],
  partySteps: [],
  idealCols: 3,
  baseDurationMs: 18000,
}

const SAMPLE_DRAFT: DraftState = {
  mats: [{ partIndex: 0, n: 'pack.pdf', k: 'pdf', pages: 2 }],
  segs: [
    { id: 's1', t: 'contract', fn: '合同', refs: [{ mi: 0, p: 1 }], manual: false, md: '正文一', splitRef: { jobId: 'j1', pk: 1 } },
    { id: 's2', t: 'license', fn: '执照', refs: [{ mi: 0, p: 2 }], manual: false, md: '正文二', splitRef: { jobId: 'j1', pk: 2 } },
  ],
  infos: [{ k: '委托人', v: '甲方公司', src: '自动识别', srcRef: { mi: 0, p: 1 } }],
  engineDisagreements: [
    {
      page_no: 1,
      kind: 'line',
      severity: 'high',
      anchor_hit: true,
      similarity: 0.5,
      context: '测试行',
      variants: [
        { engine: 'mineru', text: 'A' },
        { engine: 'paddleocr_vl', text: 'B' },
      ],
    },
  ],
}

describe('ReplayHudBar & ReplayDock', () => {
  it('renders collapsed pill by default, expands on click, and triggers all player controls', () => {
    const callbacks = {
      onToggleOpen: vi.fn(),
      onTogglePause: vi.fn(),
      onRestart: vi.fn(),
      onSeek: vi.fn(),
      onSpeedChange: vi.fn(),
      onBgmChange: vi.fn(),
      onToggleFollow: vi.fn(),
      onToggleSfx: vi.fn(),
      onVolumeChange: vi.fn(),
      onStop: vi.fn(),
    }

    const { rerender } = render(
      <ReplayHudBar
        open={false}
        script={MOCK_SCRIPT}
        progress={0.42}
        stepTitle="STEP 2 · 精扫"
        activeActIdx={1}
        paused={false}
        speed={0.5}
        bgmStyle="off"
        autoFollow={true}
        sfxOn={true}
        volumePct={135}
        {...callbacks}
      />,
    )

    expect(screen.getByTestId('replay-hud-collapsed')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '退出推演' }))
    fireEvent.click(screen.getByText('播放器'))
    expect(callbacks.onStop).toHaveBeenCalledTimes(1)
    expect(callbacks.onToggleOpen).toHaveBeenCalledTimes(1)

    rerender(
      <ReplayHudBar
        open={true}
        script={MOCK_SCRIPT}
        progress={0.42}
        stepTitle="STEP 2 · 精扫"
        activeActIdx={1}
        paused={true}
        speed={0.5}
        bgmStyle="off"
        autoFollow={false}
        sfxOn={false}
        volumePct={135}
        {...callbacks}
      />,
    )

    expect(screen.getByTestId('replay-hud-expanded')).toBeTruthy()
    fireEvent.click(screen.getByText('继续'))
    expect(callbacks.onTogglePause).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByText('星际律动'))
    expect(callbacks.onBgmChange).toHaveBeenCalledWith('cyber')
    const speedBtns = screen.getByRole('group', { name: '倍速' }).querySelectorAll('button')
    fireEvent.click(speedBtns[1]!)
    expect(callbacks.onSpeedChange).toHaveBeenCalledWith(0.8)
    fireEvent.click(screen.getByText('重播'))
    expect(callbacks.onRestart).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByText('跟焦'))
    expect(callbacks.onToggleFollow).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole('button', { name: '开启声音' }))
    expect(callbacks.onToggleSfx).toHaveBeenCalledTimes(1)
    fireEvent.change(screen.getByRole('slider', { name: '音效音量' }), { target: { value: '100' } })
    expect(callbacks.onVolumeChange).toHaveBeenCalledWith(100)
    fireEvent.click(screen.getByText(/分歧精校/))
    expect(callbacks.onSeek).toHaveBeenCalled()

    const bar = screen.getByRole('slider', { name: '推演进度' })
    bar.getBoundingClientRect = () => ({ left: 0, top: 0, right: 200, bottom: 10, width: 200, height: 10, x: 0, y: 0, toJSON: () => ({}) })
    fireEvent.click(bar, { clientX: 100 })
    expect(callbacks.onSeek).toHaveBeenLastCalledWith(0.5)
    fireEvent.keyDown(bar, { key: 'ArrowRight' })
    fireEvent.keyDown(bar, { key: 'ArrowLeft' })

    // Also render active/unpaused/unsplit branch variants
    rerender(
      <ReplayHudBar
        open={true}
        script={{ ...MOCK_SCRIPT, hasDisagreements: false, hasCuts: false }}
        progress={0.42}
        stepTitle="STEP 2 · 精扫"
        activeActIdx={1}
        paused={false}
        speed={1}
        bgmStyle="cyber"
        autoFollow={true}
        sfxOn={true}
        volumePct={135}
        {...callbacks}
      />,
    )
    expect(screen.getByText('暂停')).toBeTruthy()
    expect(screen.getByText('③ 无分歧(跳过)')).toBeTruthy()
    expect(screen.getByText('④ 连贯确认 & 溯源')).toBeTruthy()
  })

  it('renders ReplayDock slot states and HUD toggle button', () => {
    const onToggleHud = vi.fn()
    const { rerender } = render(
      <ReplayDock
        stepTag="STEP 1"
        stepDesc="自检中"
        slots={[
          { key: 'mineru', callsign: 'MinerU 主擎', color: '#16a34a' },
          { key: 'blade', callsign: '边界裁切师', color: '#7c3aed' },
        ]}
        activeKeys={[]}
        bootedCount={1}
        hudOpen={false}
        onToggleHud={onToggleHud}
      />,
    )
    expect(screen.getByTestId('replay-dock')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '打开导演播放器' }))
    expect(onToggleHud).toHaveBeenCalledTimes(1)

    rerender(
      <ReplayDock
        stepTag="STEP 2"
        stepDesc="扫字中"
        slots={[
          { key: 'mineru', callsign: 'MinerU 主擎', color: '#16a34a' },
          { key: 'blade', callsign: '边界裁切师', color: '#7c3aed' },
        ]}
        activeKeys={['mineru']}
        bootedCount={2}
        hudOpen={true}
        onToggleHud={onToggleHud}
      />,
    )
    expect(screen.getByRole('button', { name: '收起导演播放器' })).toBeTruthy()
  })
})

describe('ReplayStageOverlay & useReplayDirector', () => {
  const origGetContext = HTMLCanvasElement.prototype.getContext
  const origRaf = window.requestAnimationFrame
  const origCancelRaf = window.cancelAnimationFrame

  beforeEach(() => {
    const fakeCtx = {
      setTransform: vi.fn(),
      clearRect: vi.fn(),
      save: vi.fn(),
      restore: vi.fn(),
      beginPath: vi.fn(),
      setLineDash: vi.fn(),
      moveTo: vi.fn(),
      lineTo: vi.fn(),
      stroke: vi.fn(),
      arc: vi.fn(),
      fill: vi.fn(),
      translate: vi.fn(),
      rotate: vi.fn(),
      fillText: vi.fn(),
    }
    HTMLCanvasElement.prototype.getContext = vi.fn(() => fakeCtx) as unknown as typeof HTMLCanvasElement.prototype.getContext
  })

  afterEach(() => {
    HTMLCanvasElement.prototype.getContext = origGetContext
    window.requestAnimationFrame = origRaf
    window.cancelAnimationFrame = origCancelRaf
  })

  it('renders canvas stage overlay, bots, tethers, projectiles, shockwaves, callout, and finale', () => {
    let scheduledCb: FrameRequestCallback | null = null
    window.requestAnimationFrame = vi.fn((cb) => {
      scheduledCb = cb
      return 1
    })
    window.cancelAnimationFrame = vi.fn()

    const botTargetsRef = {
      current: new Map<string, ActiveBotTarget>([
        [
          'mineru',
          {
            key: 'mineru',
            tx: 120,
            ty: 200,
            tether: { x: 240, y: 200, color: '#16a34a', dashed: true },
            reticle: { x: 180, y: 200, r: 20, color: '#f59e0b' },
          },
        ],
      ]),
    }
    const projectilesRef = {
      current: [
        { sx: 10, sy: 10, cx: 50, cy: 0, tx: 100, ty: 100, p: 0.2, speed: 0.05, color: '#16a34a', label: '→ 1' },
        { sx: 10, sy: 10, cx: 50, cy: 0, tx: 100, ty: 100, p: 0.99, speed: 0.05, color: '#16a34a' },
      ] as StageProjectile[],
    }
    const shockwavesRef = {
      current: [
        { kind: 'ring', x: 50, y: 50, r: 10, maxR: 40, life: 0.8, color: '#f59e0b' },
        { kind: 'slash', x1: 10, y1: 10, x2: 10, y2: 90, life: 0.8, color: '#a855f7' },
        { kind: 'ring', x: 10, y: 10, r: 10, maxR: 20, life: 0.01, color: '#fff' },
      ] as StageShockwave[],
    }

    const rewindTopRef: { current: number | null } = { current: 120 }
    render(
      <ReplayStageOverlay
        script={MOCK_SCRIPT}
        slots={[
          { key: 'mineru', callsign: 'MinerU 主擎', color: '#16a34a' },
          { key: 'paddleocr_vl', callsign: 'VL 视觉', color: '#f59e0b' },
          { key: 'spark', callsign: '分歧质检官', color: '#ef4444' },
          { key: 'blade', callsign: '边界裁切师', color: '#7c3aed' },
        ]}
        progress={0.97}
        stepTag="STEP 4"
        stepDesc="收官"
        activeActIdx={3}
        activeDockKeys={['mineru']}
        bootedCount={4}
        rewindTopRef={rewindTopRef}
        callout={{ x: 200, y: 200, color: '#f59e0b', tag: '⚡ 分歧', body: '差异说明' }}
        showFinale={true}
        hudOpen={false}
        paused={false}
        speed={0.5}
        bgmStyle="off"
        autoFollow={true}
        sfxOn={true}
        volumePct={135}
        botTargetsRef={botTargetsRef}
        projectilesRef={projectilesRef}
        shockwavesRef={shockwavesRef}
        onToggleHud={vi.fn()}
        onTogglePause={vi.fn()}
        onRestart={vi.fn()}
        onSeek={vi.fn()}
        onSpeedChange={vi.fn()}
        onBgmChange={vi.fn()}
        onToggleFollow={vi.fn()}
        onToggleSfx={vi.fn()}
        onVolumeChange={vi.fn()}
        onStop={vi.fn()}
      />,
    )

    expect(screen.getByTestId('replay-stage-overlay')).toBeTruthy()
    expect(screen.getByText('RECOGNITION PIPELINE COMPLETE')).toBeTruthy()
    // Execute animation frames covering both active and hidden rewind curtain
    expect(scheduledCb).not.toBeNull()
    act(() => {
      scheduledCb?.(1000)
    })
    expect(projectilesRef.current).toHaveLength(1)
    expect(shockwavesRef.current).toHaveLength(2)
    act(() => {
      rewindTopRef.current = null
      scheduledCb?.(1016)
    })
  })

  it('drives full lifecycle in useReplayDirector including controls, seek, wheel yield, and completion', () => {
    const rafQueue: FrameRequestCallback[] = []
    window.requestAnimationFrame = vi.fn((cb) => {
      rafQueue.push(cb)
      return rafQueue.length
    })
    window.cancelAnimationFrame = vi.fn()

    const flowWrapEl = document.createElement('div')
    const { result, unmount } = renderHook(() =>
      useReplayDirector({ draft: SAMPLE_DRAFT, flowWrapEl, maxColsAllowed: 4 }),
    )

    expect(result.current.canReplay).toBe(true)
    expect(result.current.active).toBe(false)

    act(() => {
      result.current.startReplay()
    })
    expect(result.current.active).toBe(true)
    expect(result.current.overlayProps?.hudOpen).toBe(false)
    expect(result.current.overlayProps?.bgmStyle).toBe('off')
    expect(result.current.overlayProps?.speed).toBe(0.5)

    // Exercise user wheel yield & control callbacks
    act(() => {
      flowWrapEl.dispatchEvent(new Event('wheel'))
      result.current.overlayProps?.onToggleHud()
      result.current.overlayProps?.onSpeedChange(2)
      result.current.overlayProps?.onBgmChange('cyber')
      result.current.overlayProps?.onTogglePause()
      result.current.overlayProps?.onTogglePause()
      result.current.overlayProps?.onToggleSfx()
    })
    act(() => {
      result.current.overlayProps?.onVolumeChange(120)
      result.current.overlayProps?.onToggleFollow()
      result.current.overlayProps?.onSeek(0.6)
    })

    // Step frames through disagreement station (callout + engineFocus) and finale to completion
    act(() => {
      rafQueue.shift()?.(100)
    })
    act(() => {
      result.current.overlayProps?.onSeek(0.97)
      rafQueue.shift()?.(164)
    })
    act(() => {
      result.current.overlayProps?.onSeek(0.99)
      for (let i = 0; i < 6; i++) {
        rafQueue.shift()?.(200 + i * 64)
      }
    })
    expect(result.current.active).toBe(false)

    // Restart and stop manually
    act(() => {
      result.current.startReplay()
    })
    act(() => {
      result.current.overlayProps?.onStop()
    })
    expect(result.current.active).toBe(false)
    unmount()
  })
})
