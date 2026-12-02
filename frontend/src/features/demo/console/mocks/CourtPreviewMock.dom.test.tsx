// @vitest-environment jsdom
/**
 * 一张网 6 步预览页的演出契约。
 *
 * ## 为什么非测不可
 *
 * 这一段原来是一次性静态渲染的（6 步当帧全亮、只高亮第 6 步）。现场主持人要讲
 * 「先把法院、立案须知、案由、材料、案件要素一项项填好，最后停在预览页」——原样
 * 观众只看到结论。所以这里钉住四条：
 * 1. 挂载后从第 1 步起**逐点点亮**（已完成的打勾 / 当前的唯一高亮 / 未到的淡化）；
 * 2. 走满 6 步**停在预览核对**，不往下演、不自动提交（提交按钮必须仍是禁用的红线态）；
 * 3. 慢放旋钮真的控速（`pacedMs`：slow 档单步 ×2）；
 * 4. 减少动效时直接铺满 6 步，不播。
 *
 * 另外钉一条「重进入要重演」：控制台第 10/11 步都落在同一站，组件不重挂，
 * 步号一变（= 主持人翻回来重讲）就要从第 1 步重来。
 */
import { act, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { setDemoPace, setDemoStepIndex } from '../demo-mode'
import { CourtPreviewMock } from './CourtPreviewMock'

/** 与组件里 `PREVIEW_STEP_MS` 同一个节拍（900ms）：演出节奏的契约，不是实现细节。 */
const PREVIEW_STEP_MS = 900

const FIELDS = [
  { label: '案件类型', value: '民事一审' },
  { label: '案由', value: '买卖合同纠纷（0300）' },
  { label: '原告（法人）', value: '广州恒晟五金有限公司' }, // privacy-allow
]

/** 6 步进度条上每一步的状态：done=已打勾 / current=唯一高亮 / todo=还没到（淡化） */
function stepStates(): string[] {
  return Array.from(document.querySelectorAll('[data-step-state]')).map((el) => el.getAttribute('data-step-state') ?? '')
}

function advanceSteps(n: number) {
  for (let i = 0; i < n; i += 1) {
    act(() => {
      vi.advanceTimersByTime(PREVIEW_STEP_MS)
    })
  }
}

function renderMock() {
  return render(<CourtPreviewMock fields={FIELDS} stopNote="停在预览页，等律师自己核对后提交" />)
}

beforeEach(() => {
  vi.useFakeTimers()
  // 演示存档（模式 / 步号 / 慢放档）是同一个 localStorage + sessionStorage，用例之间必须清干净
  window.localStorage.clear()
  window.sessionStorage.clear()
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  window.localStorage.clear()
  window.sessionStorage.clear()
})

describe('CourtPreviewMock：6 步逐步点亮', () => {
  it('挂载后从第 1 步起逐个点亮，已完成的打勾、当前的高亮、未到的淡化', () => {
    renderMock()
    expect(stepStates()).toEqual(['current', 'todo', 'todo', 'todo', 'todo', 'todo'])

    advanceSteps(1)
    expect(stepStates()).toEqual(['done', 'current', 'todo', 'todo', 'todo', 'todo'])

    advanceSteps(3)
    expect(stepStates()).toEqual(['done', 'done', 'done', 'done', 'current', 'todo'])
  })

  it('走满 6 步停在预览核对：不再往下演，也不自动提交', () => {
    renderMock()
    advanceSteps(5)
    expect(stepStates()).toEqual(['done', 'done', 'done', 'done', 'done', 'current'])

    // 再多等十拍也不动：第 6 步就是终点，不能演出「已提交」
    advanceSteps(10)
    expect(stepStates()).toEqual(['done', 'done', 'done', 'done', 'done', 'current'])

    const submit = screen.getByRole('button', { name: /提交立案申请/ }) as HTMLButtonElement
    expect(submit.disabled).toBe(true)
    expect(screen.getByText('立案流程执行完成（已到预览页，未提交）')).toBeTruthy()
  })

  it('慢放旋钮控速：slow 档单步 1800ms（经 pacedMs ×2）', () => {
    setDemoPace('slow')
    renderMock()

    act(() => {
      vi.advanceTimersByTime(PREVIEW_STEP_MS * 2 - 1)
    })
    expect(stepStates()).toEqual(['current', 'todo', 'todo', 'todo', 'todo', 'todo'])

    act(() => {
      vi.advanceTimersByTime(1)
    })
    expect(stepStates()).toEqual(['done', 'current', 'todo', 'todo', 'todo', 'todo'])
  })

  it('减少动效：直接铺满 6 步，不播', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: true }))
    renderMock()

    expect(stepStates()).toEqual(['done', 'done', 'done', 'done', 'done', 'current'])
  })

  it('控制台翻回这一步（步号变化）时从第 1 步重演', () => {
    renderMock()
    advanceSteps(5)
    expect(stepStates()[4]).toBe('done')

    act(() => {
      setDemoStepIndex(11)
    })
    expect(stepStates()).toEqual(['current', 'todo', 'todo', 'todo', 'todo', 'todo'])
  })
})
