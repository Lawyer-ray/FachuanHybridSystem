import { describe, expect, it } from 'vitest'

import { DEMO_TARGETS } from '../types'
import { CN_TH_SCENARIO } from './cn-th'

const KNOWN = new Set<string>([
  ...Object.values(DEMO_TARGETS),
  `${DEMO_TARGETS.revision1}-accept`,
  `${DEMO_TARGETS.revision1}-reject`,
])

describe('客户来稿 → AI 初审 → 律师复审 剧本', () => {
  it('10 幕，每幕至少 2 步', () => {
    expect(CN_TH_SCENARIO.beats).toHaveLength(10)
    for (const beat of CN_TH_SCENARIO.beats) expect(beat.steps.length).toBeGreaterThanOrEqual(2)
  })

  it('所有目标都在 data-demo 白名单里（改名字必须两边一起改）', () => {
    const missing: string[] = []
    for (const beat of CN_TH_SCENARIO.beats) {
      for (const step of beat.steps) {
        if ('to' in step && step.to && !KNOWN.has(step.to)) missing.push(`${beat.id}: ${step.to}`)
      }
    }
    expect(missing).toEqual([])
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
      'sendToClient',
      'clientConfirm',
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
