// @vitest-environment jsdom
import { render } from '@testing-library/react'
import { createElement } from 'react'
import { describe, expect, it } from 'vitest'

import { AI_FINDINGS } from '../fixtures'
import { ReviewView } from '../stage/ReviewView'
import { DEMO_TARGETS, type RevisionFixture } from '../types'
import { CN_TH_SCENARIO } from './cn-th'

const noop = () => {}

/** 复审台的最小 props：fallback 走离线纸面，不拉 OnlyOffice */
function renderReview(revisions: RevisionFixture[]) {
  const props = {
    aiState: 'done' as const, revisions, busyId: null, onDecide: noop, onLocate: noop, fileUrl: '',
    fileName: 'demo.docx', fallback: true, docClosed: false, onEditorReady: noop, onPluginMessage: noop,
    verify: { status: 'idle' as const }, onVerify: noop, onLawyerEdit: noop, lawyerEdited: false, onFinalize: noop,
    onBack: noop, messages: [], input: '', onInput: noop, onSend: noop, streaming: false, version: 1, evidence: null,
  }
  return render(createElement(ReviewView, props))
}

describe('客户来稿 → AI 初审 → 律师复审 剧本', () => {
  it('9 幕，每幕至少 2 步', () => {
    expect(CN_TH_SCENARIO.beats).toHaveLength(9)
    for (const beat of CN_TH_SCENARIO.beats) expect(beat.steps.length).toBeGreaterThanOrEqual(2)
  })

  it('剧本的修订目标真的落在复审台 DOM 上（DOM 侧锚点，不与被测常量同源自证）', () => {
    // 锚点是**渲染出来的 DOM**：fixture id 来自 fixtures.ts，与 DEMO_TARGETS 只是人工对齐，
    // 所以改常量值 / 改手写模板任一侧都会让下面的差集非空——这才是「改名两边一起改」。
    const { container } = renderReview(AI_FINDINGS)
    const landed = new Set(
      Array.from(container.querySelectorAll('[data-demo]')).map((el) => el.getAttribute('data-demo')),
    )

    const revisionTargets = CN_TH_SCENARIO.beats
      .flatMap((beat) => beat.steps)
      .map((step) => ('to' in step ? step.to : undefined))
      .filter((to): to is string => !!to && to.startsWith('review-item-'))

    expect(revisionTargets.length).toBeGreaterThan(0)
    expect(revisionTargets.filter((to) => !landed.has(to))).toEqual([])

    // 行本身也要在 DOM 上：剧本只点 -accept 按钮，行 id 缺失同样是漂移
    const rows = [DEMO_TARGETS.revision1, DEMO_TARGETS.revision2, DEMO_TARGETS.revision3]
    expect(rows.filter((id) => !landed.has(id))).toEqual([])
  })

  it('动作名不重复拼错（do 步必须落在已知动作表里）', () => {
    const allowed = new Set([
      'openProject',
      'clientAttach',
      'clientSubmit',
      'startReview',
      'acceptFinding',
      'lawyerEdit',
      'verify',
      'finalize',
      'showEvidence',
    ])
    const bad: string[] = []
    for (const beat of CN_TH_SCENARIO.beats) {
      for (const step of beat.steps) {
        if (step.do === 'do' && !allowed.has(step.action)) bad.push(`${beat.id}: ${step.action}`)
      }
    }
    expect(bad).toEqual([])
  })
})
