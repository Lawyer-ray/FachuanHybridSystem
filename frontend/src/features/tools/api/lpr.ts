/**
 * LPR 利息计算器 REST API 客户端（小工具页）。
 *
 * 对接后端 `apps/finance/api/lpr_api.py`（前缀 `/api/v1/lpr`）：
 * - `GET  rates/latest` → `LPRRateSchema`（rate_1y / rate_5y / effective_date）
 * - `POST calculate` → `InterestCalculateResponse`（分段计息明细）
 *
 * `rate_mode: 'lpr'` 时后端可能先触发 LPR 自动同步（最长 120s），
 * 因此 calculate 请求级 timeout 放宽到 130s，避免 ky 默认 10s 提前超时。
 */
import { createApiClient } from '@/lib/api'
import type { components } from '@/types/api-schema'

export const lprApi = createApiClient({ prefix: '/api/v1/lpr' })

export type LprRate = components['schemas']['LPRRateSchema']
export type InterestCalculateRequest = components['schemas']['InterestCalculateRequest']
export type InterestCalculateResponse = components['schemas']['InterestCalculateResponse']
export type CalculationPeriod = components['schemas']['CalculationPeriodSchema']

/** 获取最新一期 LPR 利率 */
export function getLatestLprRate(): Promise<LprRate> {
  return lprApi.get('rates/latest').json<LprRate>()
}

/** 分段计算利息（LPR 模式下可能触发后端自动同步，timeout 130s） */
export function calculateInterest(payload: InterestCalculateRequest): Promise<InterestCalculateResponse> {
  return lprApi.post('calculate', { json: payload, timeout: 130_000 }).json<InterestCalculateResponse>()
}
