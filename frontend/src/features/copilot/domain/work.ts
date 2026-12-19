import type { WorkReport } from '../types'

function row(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** SSE 和历史采用同一套检查；不认识的工作卡只隐藏卡片，不影响正文。 */
export function narrowWork(value: unknown): WorkReport | undefined {
  if (!row(value) || typeof value.topic !== 'string') return
  const { steps, artifacts, quotes, renewal } = value
  if (!Array.isArray(steps) || !steps.every((s) => row(s) && typeof s.label === 'string'
    && (s.state === 'pending' || s.state === 'received' || s.state === 'check'))) return
  if (!Array.isArray(artifacts) || !artifacts.every((a) => row(a) && typeof a.artifact_id === 'string'
    && typeof a.filename === 'string' && typeof a.size === 'number' && a.size > 0)) return
  if (!Array.isArray(quotes) || !quotes.every((q) => row(q) && Number.isInteger(q.cite_no) && typeof q.quote === 'string')) return
  if (value.notice != null && typeof value.notice !== 'string') return
  if (renewal != null) {
    if (!row(renewal) || typeof renewal.blocked !== 'boolean' || typeof renewal.degraded !== 'boolean') return
    for (const items of [renewal.dates, renewal.missing, renewal.conflicts]) {
      if (!Array.isArray(items) || !items.every((item) => typeof item === 'string')) return
    }
  }
  return value as WorkReport
}
