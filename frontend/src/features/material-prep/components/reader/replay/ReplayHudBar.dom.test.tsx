// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { ReplayHudBar } from './ReplayHudBar'
import type { ReplayScript } from './replay-script'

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

describe('ReplayHudBar', () => {
  it('renders minimal collapsed pill by default and expands on manual click', () => {
    const onToggleOpen = vi.fn()
    const onBgmChange = vi.fn()
    const { rerender } = render(
      <ReplayHudBar
        open={false}
        onToggleOpen={onToggleOpen}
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
        onTogglePause={vi.fn()}
        onRestart={vi.fn()}
        onSeek={vi.fn()}
        onSpeedChange={vi.fn()}
        onBgmChange={onBgmChange}
        onToggleFollow={vi.fn()}
        onToggleSfx={vi.fn()}
        onVolumeChange={vi.fn()}
        onStop={vi.fn()}
      />,
    )

    expect(screen.getByTestId('replay-hud-collapsed')).toBeTruthy()
    expect(screen.queryByTestId('replay-hud-expanded')).toBeNull()

    fireEvent.click(screen.getByText('播放器'))
    expect(onToggleOpen).toHaveBeenCalledTimes(1)

    rerender(
      <ReplayHudBar
        open={true}
        onToggleOpen={onToggleOpen}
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
        onTogglePause={vi.fn()}
        onRestart={vi.fn()}
        onSeek={vi.fn()}
        onSpeedChange={vi.fn()}
        onBgmChange={onBgmChange}
        onToggleFollow={vi.fn()}
        onToggleSfx={vi.fn()}
        onVolumeChange={vi.fn()}
        onStop={vi.fn()}
      />,
    )

    expect(screen.getByTestId('replay-hud-expanded')).toBeTruthy()
    fireEvent.click(screen.getByText('星际律动'))
    expect(onBgmChange).toHaveBeenCalledWith('cyber')
  })
})
