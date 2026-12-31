import { createApiClient } from '@/lib/api'
import type { components } from '@/types/api-schema'

/**
 * 子项目表单用的字典检索（法院 / 仲裁委、案由）。
 *
 * 两个接口都是**按 search 子串匹配**，空 search 直接返回 []（后端片区要求），
 * 所以调用方只在有关键词时才发请求。
 */
const casesApi = createApiClient({ prefix: '/api/v1/cases' })

type CourtRow = components['schemas']['CourtSchema']
type CauseRow = components['schemas']['CauseSchema']

export interface DictionaryOption {
  /** 回填到表单里的值（法院名 / 案由本名） */
  value: string
  label: string
  /** 右侧灰字：重名区分、编码等 */
  hint?: string
}

/**
 * 法院关键词别名：律师习惯打「某市中院」「某市法院」，词库里存的是全称
 * 「某市中级人民法院」「某市人民法院」。后端只做子串匹配，这里把简称展开成
 * 多个查询词再合并，避免「中院」搜不到全称。
 */
export function expandCourtQueries(keyword: string): string[] {
  const kw = keyword.trim()
  if (!kw) return []
  const queries = [kw]
  if (kw.includes('最高院')) queries.push(kw.replaceAll('最高院', '最高人民法院'))
  else if (kw.includes('高院')) queries.push(kw.replaceAll('高院', '高级人民法院'))
  if (kw.includes('中院')) queries.push(kw.replaceAll('中院', '中级人民法院'))
  if (kw.includes('法院') && !kw.includes('人民法院')) {
    queries.push(kw.replaceAll('法院', '人民法院'))
  }
  return [...new Set(queries)]
}

/** 按关键词搜法院（含「中院 / 法院」等简称展开） */
export async function fetchCourts(keyword: string, signal?: AbortSignal): Promise<DictionaryOption[]> {
  const queries = expandCourtQueries(keyword)
  if (queries.length === 0) return []
  const batches = await Promise.all(
    queries.map((search) =>
      casesApi
        .get('courts-data', { searchParams: { search, limit: '20' }, signal })
        .json<CourtRow[]>()
        .catch(() => [] as CourtRow[]),
    ),
  )
  const seen = new Set<string>()
  const out: DictionaryOption[] = []
  for (const row of batches.flat()) {
    const name = row.name?.trim()
    if (!name || seen.has(name)) continue
    seen.add(name)
    out.push({ value: name, label: name })
  }
  return out
}

/** 去掉后端展示名尾部的 `-<id>`（同 project-name.ts 的口径） */
function causeLabel(row: CauseRow): string {
  return (row.raw_name || row.name || '').replace(/-\d+$/, '').trim()
}

/** 按关键词搜案由；重名条目用 code / id 做右侧区分（没有就跳过） */
export async function fetchCauses(keyword: string, signal?: AbortSignal): Promise<DictionaryOption[]> {
  const search = keyword.trim()
  if (!search) return []
  const rows = await casesApi
    .get('causes-data', { searchParams: { search, limit: '30' }, signal })
    .json<CauseRow[]>()
  const labels = rows.map(causeLabel)
  const counts = new Map<string, number>()
  for (const label of labels) counts.set(label, (counts.get(label) ?? 0) + 1)
  const seen = new Set<string>()
  const out: DictionaryOption[] = []
  for (let i = 0; i < rows.length; i++) {
    const row = rows[i]
    const label = labels[i]
    if (!row || !label) continue
    const dup = (counts.get(label) ?? 0) > 1
    const hint = dup ? (row.code || row.id) : undefined
    const key = `${label}|${hint ?? ''}`
    if (seen.has(key)) continue
    seen.add(key)
    out.push({ value: label, label, hint })
  }
  return out
}
