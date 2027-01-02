/**
 * Bot 协作编组（前店后厂产线模板）类型与 API 客户端。
 */

import { api } from '@/lib/api'

export interface BotTeamOut {
  team_id: string
  name: string
  description: string
  producer_bot_ids: string[]
  enable_cross_critique: boolean
  reviewer_bot_ids: string[]
  synthesizer_bot_id: string
  rubric_id: string
  is_builtin: boolean
  owner_id: number | null
  created_at: string
  updated_at: string
}

export interface BotTeamIn {
  name: string
  description?: string
  producer_bot_ids: string[]
  enable_cross_critique?: boolean
  reviewer_bot_ids?: string[]
  synthesizer_bot_id?: string
  rubric_id?: string
}

export const BOT_TEAMS_QUERY_KEY = ['agent', 'bot-teams'] as const

export function fetchBotTeams(): Promise<BotTeamOut[]> {
  return api.get('agent/bot-teams').json<BotTeamOut[]>()
}

export function createBotTeam(input: BotTeamIn): Promise<BotTeamOut> {
  return api.post('agent/bot-teams', { json: input }).json<BotTeamOut>()
}

export function updateBotTeam(teamId: string, patch: Partial<BotTeamIn>): Promise<BotTeamOut> {
  return api.patch(`agent/bot-teams/${teamId}`, { json: patch }).json<BotTeamOut>()
}

export function deleteBotTeam(teamId: string): Promise<{ ok: boolean }> {
  return api.delete(`agent/bot-teams/${teamId}`).json<{ ok: boolean }>()
}
