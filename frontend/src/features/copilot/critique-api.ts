/**
 * 受控 1 轮交叉质证 API 客户端（`/api/v1/agent/sessions/{id}/cross-critique`）。
 */

import { api } from '@/lib/api'

export interface CritiqueEntryOut {
  lane: string
  label: string
  model: string
  consensus: string
  objections: string
  revision: string
  error: string
}

export interface CrossCritiqueOut {
  critique_id: string
  session_id: string
  turn: number
  lanes: string[]
  entries: CritiqueEntryOut[]
  summary: string
  created_at: string
}

export function fetchCrossCritique(sessionId: string, turn: number): Promise<CrossCritiqueOut | null> {
  return api
    .get(`agent/sessions/${sessionId}/cross-critique`, { searchParams: { turn } })
    .json<CrossCritiqueOut | null>()
}

export function runCrossCritique(
  sessionId: string,
  input: { turn: number; agents: string[]; round_focus?: string },
): Promise<CrossCritiqueOut> {
  return api
    .post(`agent/sessions/${sessionId}/cross-critique`, {
      json: input,
      timeout: 120_000,
    })
    .json<CrossCritiqueOut>()
}
