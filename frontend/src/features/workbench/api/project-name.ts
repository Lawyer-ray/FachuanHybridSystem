import { createApiClient } from '@/lib/api'

/**
 * 项目名自动补全的数据源：**当事人（Client）** 与 **案由（cause）**。
 *
 * 两句律师常用的句式「甲诉乙买卖合同纠纷」里，甲乙来自客户库、案由来自案由词库——
 * 都是库里已有的数据，不该让人裸敲。这里只做两个「按关键词搜」的薄封装：
 *
 * - `GET /api/v1/client/clients?search=` → 当事人（带 `is_our_client`，据此判断原告/被告倾向）
 * - `GET /api/v1/cases/causes-data?search=` → 案由
 *
 * ⚠️ `causes-data` **不带 search 就返回空数组**（后端片区要求），所以「预热词库」也得
 * 传一个宽词（见 `listCauseDictionary`）。
 */
const clientApi = createApiClient({ prefix: '/api/v1/client' })
const casesApi = createApiClient({ prefix: '/api/v1/cases' })

export interface NameSuggestion {
  kind: 'client' | 'cause'
  /** 客户 id（案由没有） */
  id?: number
  label: string
  /** 右侧灰字说明：我方/对方、案由类别等 */
  hint?: string
}

interface ClientRow {
  id?: number | null
  name: string
  is_our_client?: boolean
  client_type?: string
}

interface CauseRow {
  id?: number
  /** 后端 `CauseSchema.name` 是**带 id 后缀**的展示名（"买卖合同纠纷-9142"），
   *  拿来解析/回填会把 `-9142` 写进项目名。 */
  name: string
  /** 干净的案由本名（"买卖合同纠纷"）——解析与回填只用这个 */
  raw_name?: string | null
}

/** 按关键词搜当事人（最多 6 条：下拉里再多就翻不动了） */
export async function searchClientSuggestions(keyword: string): Promise<NameSuggestion[]> {
  const rows = await clientApi
    .get('clients', { searchParams: { search: keyword, page_size: 6 } })
    .json<ClientRow[]>()
  return (rows ?? []).slice(0, 6).map((c) => ({
    kind: 'client' as const,
    id: c.id ?? undefined,
    label: c.name,
    hint: c.is_our_client ? '我方' : '对方',
  }))
}

/**
 * 去掉后端展示名尾部的 `-<id>`。
 *
 * 后端的 `name` 是「本名-id」（同一案由在多套词库里有同名的，靠 id 区分），
 * 直接拿它做后缀匹配会让「买卖合同纠纷」永远匹配不上，直接回填又会把 `-9142`
 * 写进项目名。`raw_name` 才是本名；缺失时才退回这一步。
 */
function stripCauseSuffix(name: string): string {
  return name.replace(/-\d+$/, '')
}

/** 按关键词搜案由 */
export async function searchCauseSuggestions(keyword: string): Promise<NameSuggestion[]> {
  const rows = await casesApi
    .get('causes-data', { searchParams: { search: keyword, limit: 6 } })
    .json<CauseRow[]>()
  return (rows ?? [])
    .slice(0, 6)
    .map((c) => ({ kind: 'cause' as const, label: c.raw_name || stripCauseSuffix(c.name), hint: '案由' }))
}

/**
 * 案由**词库**（供项目名解析做后缀匹配）。
 *
 * 后端要求带 search 才返回，所以这里用一个宽词抓一批（含「纠纷」的常见案由），
 * 前端缓存 30 分钟。抓不全时解析会保守地把整段留在被告里，不会截错。
 */
export async function listCauseDictionary(): Promise<string[]> {
  const rows = await casesApi
    .get('causes-data', { searchParams: { search: '纠纷', limit: 200 } })
    .json<CauseRow[]>()
  return (rows ?? []).map((c) => c.raw_name || stripCauseSuffix(c.name)).filter(Boolean)
}
