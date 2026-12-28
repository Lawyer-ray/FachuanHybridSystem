/**
 * 设置域 API：系统状态卡片只读端点 + 后端 SystemConfig 管理员读写端点。
 *
 * 后端挂载前缀确认（apiSystem/apiSystem/api.py）：
 * - `/task-queue/cluster-status`
 * - `/llm/models`、`/llm/test-connection`
 * - `/agent/usage`
 * - `/organization/me`
 * - `/config/system-configs`（GET / POST / PUT / PATCH /{key} / DELETE /{key} / POST init-defaults / POST clear-cache）
 */

import { api } from '@/lib/api'
import type {
  SystemConfigClearCacheResult,
  SystemConfigCreatePayload,
  SystemConfigInitDefaultsResult,
  SystemConfigItem,
  SystemConfigListResponse,
  SystemConfigPatchPayload,
} from './types'

/** Django-Q 集群活性（clusters=null 表示无法探测，≠ 0 个集群） */
export interface QClusterStatus {
  clusters: number | null
  queue_depth: number
  succeeded_today: number
  failed_today: number
  last_success_at: string | null
  last_failed_at: string | null
  broker_error: string | null
}

export interface LlmModelInfo {
  id: string
  name: string
  backend: string
  context_window: number
}

/** /agent/usage 的消费投影（只取状态卡要看的字段） */
export interface AgentUsageSummary {
  runs: number
  ok_runs: number
  error_runs: number
  cancelled_runs: number
  error_rate: number
  avg_duration_ms: number
}

export interface LlmTestResult {
  ok: boolean
  model?: string
  backend?: string
  error?: string
}

export async function fetchQClusterStatus(): Promise<QClusterStatus> {
  return api.get('task-queue/cluster-status').json<QClusterStatus>()
}

export async function fetchLlmModels(): Promise<LlmModelInfo[]> {
  const res = await api.get('llm/models').json<{ models: LlmModelInfo[] }>()
  return res.models
}

export async function fetchAgentUsage(days = 1): Promise<AgentUsageSummary> {
  return api.get('agent/usage', { searchParams: { days: String(days) } }).json<AgentUsageSummary>()
}

/** 连通性测试（后端限定管理员；无权限时接口会返回错误文案，原样展示） */
export async function testLlmConnection(modelId: string): Promise<LlmTestResult> {
  return api.post('llm/test-connection', { searchParams: { model_id: modelId } }).json<LlmTestResult>()
}

/** 后端活性探针：测一次鉴权 GET 的往返耗时（ms）。请求失败即视为后端不可达。 */
export async function probeBackend(): Promise<number> {
  const startedAt = performance.now()
  await api.get('organization/me').json()
  return Math.round(performance.now() - startedAt)
}

// ─── 系统配置（SystemConfig，管理员专属）──────────────────────────────────────

/** 拉取全部系统配置（含已禁用项），按分类分组并携带元数据与安全掩码概览 */
export async function fetchSystemConfigs(): Promise<SystemConfigListResponse> {
  return api
    .get('config/system-configs', { searchParams: { include_inactive: 'true' } })
    .json<SystemConfigListResponse>()
}

/** 局部更新单个系统配置项（敏感项不传 value 表示保留原密文不变） */
export async function patchSystemConfig(
  key: string,
  payload: SystemConfigPatchPayload,
): Promise<SystemConfigItem> {
  return api.patch(`config/system-configs/${encodeURIComponent(key)}`, { json: payload }).json<SystemConfigItem>()
}

/** 新增自定义系统配置项 */
export async function createSystemConfig(payload: SystemConfigCreatePayload): Promise<SystemConfigItem> {
  return api.post('config/system-configs', { json: payload }).json<SystemConfigItem>()
}

/** 删除系统配置项 */
export async function deleteSystemConfig(key: string): Promise<{ success: boolean }> {
  return api.delete(`config/system-configs/${encodeURIComponent(key)}`).json<{ success: boolean }>()
}

/** 初始化缺失的默认系统配置项（幂等，跳过 AI 平台 / 解析平台） */
export async function initDefaultSystemConfigs(): Promise<SystemConfigInitDefaultsResult> {
  return api.post('config/system-configs/init-defaults').json<SystemConfigInitDefaultsResult>()
}

/** 清除服务端全部系统配置缓存 */
export async function clearSystemConfigCache(): Promise<SystemConfigClearCacheResult> {
  return api.post('config/system-configs/clear-cache').json<SystemConfigClearCacheResult>()
}
