/**
 * 诉讼线演示后端接口封装（对接 `/api/v1/demo/litigation/*`）。
 *
 * 内置 3 秒超时兜底：任意 `run` 动作超过 3s 或异常时自动返回 `timedOut: true`
 * 及对应预置兜底截图路径，确保比赛现场永不卡死。
 */

import { createApiClient } from '@/lib/api'

import type { DemoRunAction } from './stations'

const demoApi = createApiClient({ retry: 0, timeout: 10_000 })

export interface DemoArchiveFileItem {
  name: string
  size_bytes: number
  is_final_pdf: boolean
}

export interface DemoContext {
  db_name: string
  contract_id: number
  case_id: number
  pack_message_id: number
  court_source_id: number | null
  court_sms_id: number | null
  oa_case_number: string | null
  has_final_archive_pdf: boolean
  final_archive_pdf_name: string | null
  final_archive_pdf_url: string | null
  archive_files: DemoArchiveFileItem[]
}

export interface DemoRunResult {
  success: boolean
  action: DemoRunAction
  elapsed_ms: number
  summary: string
  timedOut?: boolean
  fallbackImage?: string
  case_number?: string | null
  stages?: string[] | null
  lanes?: Array<{ lane: string; agent: string; score: number; verdict: string }> | null
  synthesis?: string | null
  new_count?: number | null
  message_ids?: number[] | null
  source_id?: number | null
  steps?: string[] | null
  wechat_job_id?: string | null
  records?: Array<{ sms_id: number; original: string; renamed: string; status: string }> | null
  filename?: string | null
  folder_path?: string | null
}

export const DEFAULT_DEMO_CONTEXT: DemoContext = {
  db_name: 'fachuan_demo',
  contract_id: 1,
  case_id: 1,
  pack_message_id: 1,
  court_source_id: null,
  court_sms_id: null,
  oa_case_number: null,
  has_final_archive_pdf: false,
  final_archive_pdf_name: null,
  final_archive_pdf_url: null,
  archive_files: [],
}

export const FALLBACK_SCREENSHOT_MAP: Record<DemoRunAction, string> = {
  generate_contract: '/demo-litigation/fallbacks/oa-filing.png',
  oa_filing: '/demo-litigation/fallbacks/oa-filing.png',
  multi_agent_score: '/demo-litigation/fallbacks/multi-agent-score.png',
  court_inbox_sync: '/demo-litigation/fallbacks/court-inbox-sync.png',
  court_sms_bridge: '/demo-litigation/fallbacks/court-sms-bridge.png',
}

const RUN_TIMEOUT_MS = 3_000

export async function fetchDemoContext(): Promise<DemoContext> {
  try {
    return await demoApi.get('demo/litigation/context').json<DemoContext>()
  } catch {
    return DEFAULT_DEMO_CONTEXT
  }
}

export async function runDemoActionWithFallback(
  action: DemoRunAction,
  timeoutMs = RUN_TIMEOUT_MS,
): Promise<DemoRunResult> {
  const started = Date.now()
  const fallback: DemoRunResult = {
    success: true,
    action,
    elapsed_ms: timeoutMs,
    summary: '响应超过 3 秒，已自动切换预置终态截图',
    timedOut: true,
    fallbackImage: FALLBACK_SCREENSHOT_MAP[action],
  }
  try {
    const res = await Promise.race([
      demoApi.post(`demo/litigation/run/${action}`).json<DemoRunResult>(),
      new Promise<DemoRunResult>((resolve) => {
        window.setTimeout(() => resolve(fallback), timeoutMs)
      }),
    ])
    return res
  } catch {
    return {
      ...fallback,
      elapsed_ms: Date.now() - started,
      summary: '演示接口暂不可达，已切换预置终态截图',
    }
  }
}

export async function fetchFinalArchivePdfUrl(): Promise<string | null> {
  try {
    const blob = await demoApi.get('demo/litigation/archive-pdf').blob()
    return URL.createObjectURL(blob)
  } catch {
    return null
  }
}
