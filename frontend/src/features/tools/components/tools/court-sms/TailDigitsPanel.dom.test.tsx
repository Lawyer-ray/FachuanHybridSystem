// @vitest-environment jsdom
/**
 * TailDigitsPanel 测试（jsdom）。
 *
 * 后四位是这条链路的**唯一**人工输入，三件事必须钉住：
 * 1. 提前说清这台机器会怎么取文书（直连接口 / 开浏览器）；
 * 2. 输入只留 4 位字母数字（粘进来的空格、全角字符都要吃掉）；
 * 3. 跑起来以后提示位让给进度文案（「正在核验手机号后四位…」）。
 */
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { TailDigitsPanel } from './TailDigitsPanel'
import { canCollect, capabilityHint, collectStageText, normalizeTailDigits } from './collect-messages'

const API_CAP = { mode: 'api' as const, plugins: true, uses_browser: false }
const BROWSER_CAP = { mode: 'browser' as const, plugins: false, uses_browser: true }

describe('TailDigitsPanel', () => {
  it('有插件：提示直连接口，不吓唬人说要开浏览器', () => {
    render(<TailDigitsPanel digits="" onDigitsChange={vi.fn()} capability={API_CAP} />)

    expect(screen.getByText(/本机有插件：直连法院接口核验后四位/)).toBeTruthy()
  })

  it('没插件：明确要求填后四位，并说明会用浏览器打开送达页', () => {
    render(<TailDigitsPanel digits="" onDigitsChange={vi.fn()} capability={BROWSER_CAP} />)

    expect(screen.getByText(/没有私有插件，必须填手机号后四位/)).toBeTruthy()
  })

  it('必填：input 带 required / aria-required，提示位前面有「必填」标识', () => {
    render(<TailDigitsPanel digits="" onDigitsChange={vi.fn()} capability={BROWSER_CAP} required />)

    const input = screen.getByLabelText('手机号后四位') as HTMLInputElement
    expect(input.required).toBe(true)
    expect(input.getAttribute('aria-required')).toBe('true')
    expect(screen.getByText('必填')).toBeTruthy()
  })

  it('能力还没探到：先说「正在检查」，不留空白', () => {
    render(<TailDigitsPanel digits="" onDigitsChange={vi.fn()} capability={null} />)

    expect(screen.getByText('正在检查这台机器怎么取文书…')).toBeTruthy()
  })

  it('输入只回传 4 位字母数字', () => {
    const onDigitsChange = vi.fn()
    render(<TailDigitsPanel digits="" onDigitsChange={onDigitsChange} capability={API_CAP} />)

    fireEvent.change(screen.getByLabelText('手机号后四位'), { target: { value: ' 0 6 1 5 9 9 ' } })

    expect(onDigitsChange).toHaveBeenCalledWith('0615')
  })

  it('跑起来以后提示位显示进度文案', () => {
    render(
      <TailDigitsPanel
        digits="0615"
        onDigitsChange={vi.fn()}
        capability={API_CAP}
        progressText="正在核验手机号后四位…"
      />,
    )

    expect(screen.getByText('正在核验手机号后四位…')).toBeTruthy()
    expect(screen.queryByText(/本机有插件/)).toBeNull()
  })

  it('禁用时输入框不可编辑', () => {
    render(<TailDigitsPanel digits="0615" onDigitsChange={vi.fn()} capability={API_CAP} disabled />)

    expect((screen.getByLabelText('手机号后四位') as HTMLInputElement).disabled).toBe(true)
  })
})

describe('collect-messages', () => {
  it('collectStageText：三个阶段各有一句人话', () => {
    expect(collectStageText('queued')).toMatch(/已排队/)
    expect(collectStageText('verifying')).toBe('正在核验手机号后四位…')
    expect(collectStageText('downloading')).toBe('正在下载送达文书…')
    expect(collectStageText('done')).toBe('')
  })

  it('capabilityHint：未知 / 直连 / 浏览器三种口径', () => {
    expect(capabilityHint(null)).toMatch(/正在检查/)
    expect(capabilityHint(API_CAP)).toMatch(/直连法院接口/)
    expect(capabilityHint(BROWSER_CAP)).toMatch(/用浏览器打开/)
  })

  it('normalizeTailDigits：只留 4 位字母数字', () => {
    expect(normalizeTailDigits(' 06-15 ')).toBe('0615')
    expect(normalizeTailDigits('ab12cd')).toBe('ab12')
  })

  it('canCollect：要正文 + 正好 4 位', () => {
    expect(canCollect('短信正文', '0615')).toBe(true)
    expect(canCollect('短信正文', '061')).toBe(false)
    expect(canCollect('   ', '0615')).toBe(false)
  })
})
