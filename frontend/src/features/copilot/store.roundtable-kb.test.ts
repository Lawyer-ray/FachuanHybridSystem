import { beforeEach, describe, expect, it } from 'vitest'

import { useCopilot } from './store'
import { laneIdForBot, resolveAnswerAgents, resolveAnswerSpecs } from './store/turn'
import type { BotOut } from './types'

function makeBot(over: Partial<BotOut>): BotOut {
  return {
    bot_id: '11111111-1111-1111-1111-111111111111',
    name: '威科合同风控官',
    stage_role: 'producer',
    agent_kind: 'pi',
    model: 'claude-sonnet',
    scope_origin: 'global',
    scope_ref_id: null,
    scope_title: '',
    approval_tier: 'ask_risky',
    knowledge_scope: '',
    knowledge_base_ids: ['kb-weike', 'kb-doc-1'],
    default_rubric_id: '',
    skills: [],
    instructions: '我方立场审查',
    is_builtin: false,
    created_at: '2027-01-02T00:00:00Z',
    ...over,
  }
}

beforeEach(() => {
  useCopilot.setState({
    backends: [
      {
        kind: 'pi',
        label: 'Pi',
        description: 'Pi',
        available: true,
        reason: '',
        capabilities: { streaming: true, approval: true },
      },
      {
        kind: 'dsh',
        label: 'DSH',
        description: 'DSH',
        available: true,
        reason: '',
        capabilities: { streaming: true, approval: false },
      },
    ],
    answerAgents: [],
    answerModels: {},
    answerRoles: {},
    answerScopes: {},
    answerKbIds: {},
    roundtableBots: [],
    activeTeamId: null,
    activeTeamReviewerIds: [],
    activeTeamRubricId: '',
  })
})

describe('多 Bot 圆桌与每栏知识库配置', () => {
  it('同一引擎（pi）下勾选两个不同 Bot，生成独立 lane_id 且保留各自模型与知识库', () => {
    const botA = makeBot({
      bot_id: 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',
      name: '企查查尽调官',
      model: 'claude-sonnet',
      knowledge_base_ids: ['kb-qcc', 'kb-shared'],
    })
    const botB = makeBot({
      bot_id: 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb',
      name: '天眼查对抗官',
      model: 'deepseek-reasoner',
      knowledge_base_ids: ['kb-tyc', 'kb-shared'],
    })

    useCopilot.getState().toggleRoundtableBot(botA)
    useCopilot.getState().toggleRoundtableBot(botB)

    const state = useCopilot.getState()
    const lanes = resolveAnswerAgents(state)
    const specs = resolveAnswerSpecs(state)

    expect(lanes).toEqual([laneIdForBot(botA.bot_id), laneIdForBot(botB.bot_id)])
    expect(specs).toHaveLength(2)
    expect(specs[0]).toMatchObject({
      kind: 'pi',
      bot_id: botA.bot_id,
      label: '企查查尽调官',
      model: 'claude-sonnet',
      knowledge_base_ids: ['kb-qcc', 'kb-shared'],
    })
    expect(specs[1]).toMatchObject({
      kind: 'pi',
      bot_id: botB.bot_id,
      label: '天眼查对抗官',
      model: 'deepseek-reasoner',
      knowledge_base_ids: ['kb-tyc', 'kb-shared'],
    })
  })

  it('套用前店后厂编组时同时填充生产车间 Bot 与评审车间配置', () => {
    const botA = makeBot({ bot_id: 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa', name: '生产A' })
    const botB = makeBot({ bot_id: 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb', name: '生产B' })
    useCopilot.getState().applyBotTeam(
      {
        team_id: 'team-1',
        name: '合同双审前店后厂组',
        description: '',
        producer_bot_ids: [botA.bot_id, botB.bot_id],
        enable_cross_critique: true,
        reviewer_bot_ids: ['rev-1'],
        synthesizer_bot_id: '',
        rubric_id: 'contract_answer_v1',
        is_builtin: false,
        owner_id: 1,
        created_at: '',
        updated_at: '',
      },
      [botA, botB],
    )
    const s = useCopilot.getState()
    expect(s.activeTeamId).toBe('team-1')
    expect(s.roundtableBots.map((b) => b.name)).toEqual(['生产A', '生产B'])
    expect(s.activeTeamReviewerIds).toEqual(['rev-1'])
    expect(s.activeTeamRubricId).toBe('contract_answer_v1')
  })

  it('普通多栏模式可为各 Agent 独立指定相同或不同的知识库', () => {
    useCopilot.setState({ answerAgents: ['pi', 'dsh'] })
    useCopilot.getState().setAnswerKbIds('pi', ['kb-weike'])
    useCopilot.getState().setAnswerKbIds('dsh', ['kb-pkulaw'])

    const specs = resolveAnswerSpecs(useCopilot.getState())
    expect(specs[0]?.knowledge_base_ids).toEqual(['kb-weike'])
    expect(specs[1]?.knowledge_base_ids).toEqual(['kb-pkulaw'])
  })
})
