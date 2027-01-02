/**
 * 设置域纯领域逻辑：配置检索、筛选、统计、多 Key 计数、模板占位符解析、布尔语义换算。
 *
 * 零 React / IO 依赖，便于单测与跨组件复用。
 */

import { parseISO } from 'date-fns'
import { CATEGORY_SHORT_LABELS, CONFIG_DOMAIN_GROUPS, SECRET_MASK_LITERAL } from './constants'
import type {
  ConfigDomainKey,
  ConfigFilterKind,
  SystemConfigGroup,
  SystemConfigItem,
  SystemConfigListResponse,
  SystemConfigPatchPayload,
} from './types'

export interface SystemConfigStats {
  total: number
  configured: number
  unconfigured: number
  secretCount: number
  inactiveCount: number
  alertCount: number
}

export interface SidebarDomainBucket {
  key: ConfigDomainKey
  label: string
  groups: SystemConfigGroup[]
}

/** 汇总系统配置指标（总计 / 已配置 / 未配置 / 敏感 / 禁用 / 异常） */
export function computeConfigStats(groups: ReadonlyArray<SystemConfigGroup>): SystemConfigStats {
  let total = 0
  let configured = 0
  let secretCount = 0
  let inactiveCount = 0
  let alertCount = 0

  for (const group of groups) {
    for (const item of group.items) {
      total += 1
      if (item.has_value) configured += 1
      if (item.is_secret) secretCount += 1
      if (!item.is_active) inactiveCount += 1
      if (item.decrypt_failed) alertCount += 1
    }
  }

  return {
    total,
    configured,
    unconfigured: total - configured,
    secretCount,
    inactiveCount,
    alertCount,
  }
}

/** 单分类配置完成度统计 */
export function groupProgress(group: SystemConfigGroup): {
  configured: number
  total: number
  hasAlert: boolean
} {
  let configured = 0
  let hasAlert = false
  for (const item of group.items) {
    if (item.has_value) configured += 1
    if (item.decrypt_failed) hasAlert = true
  }
  return { configured, total: group.items.length, hasAlert }
}

/** 将后端返回的分类组按业务领域归组供左侧导航展示；未登记的分类收进「其他分类」 */
export function organizeSidebarDomains(
  groups: ReadonlyArray<SystemConfigGroup>,
): SidebarDomainBucket[] {
  const byCategory = new Map(groups.map((g) => [g.category, g]))
  const assigned = new Set<string>()
  const buckets: SidebarDomainBucket[] = []

  for (const domain of CONFIG_DOMAIN_GROUPS) {
    const matched: SystemConfigGroup[] = []
    for (const cat of domain.categories) {
      const g = byCategory.get(cat)
      if (g) {
        matched.push(g)
        assigned.add(cat)
      }
    }
    if (matched.length > 0) {
      buckets.push({ key: domain.key, label: domain.label, groups: matched })
    }
  }

  const remaining = groups.filter((g) => !assigned.has(g.category))
  if (remaining.length > 0) {
    buckets.push({ key: 'other', label: '其他分类', groups: remaining })
  }
  return buckets
}

/** 左侧栏使用的精炼分类名 */
export function shortCategoryLabel(category: string, fallbackLabel: string): string {
  return CATEGORY_SHORT_LABELS[category] ?? fallbackLabel.replace(/配置$/, '')
}

/** 判断单条配置是否命中筛选条件与搜索词 */
export function matchesConfigFilter(
  item: SystemConfigItem,
  groupLabel: string,
  filter: ConfigFilterKind,
  query: string,
): boolean {
  if (filter === 'unconfigured' && item.has_value) return false
  if (filter === 'secret' && !item.is_secret) return false
  if (filter === 'inactive' && item.is_active) return false
  if (filter === 'alert' && !item.decrypt_failed) return false

  const q = query.trim().toLowerCase()
  if (!q) return true

  const haystack = [
    item.key,
    item.description,
    item.category,
    groupLabel,
    item.is_secret ? '' : item.value,
  ]
    .join(' ')
    .toLowerCase()

  return q.split(/\s+/).every((token) => haystack.includes(token))
}

/** 按分类 + 筛选 + 关键词过滤配置分组（空组自动剔除） */
export function filterConfigGroups(
  groups: ReadonlyArray<SystemConfigGroup>,
  {
    activeCategory,
    filter,
    query,
  }: {
    activeCategory: string | null
    filter: ConfigFilterKind
    query: string
  },
): SystemConfigGroup[] {
  const result: SystemConfigGroup[] = []
  for (const group of groups) {
    if (activeCategory && group.category !== activeCategory) continue
    const items = group.items.filter((item) => matchesConfigFilter(item, group.label, filter, query))
    if (items.length > 0) {
      result.push({ ...group, items })
    }
  }
  return result
}

/** 解析布尔型配置当前是否开启（兼容 true/false 与 1/0） */
export function isBooleanConfigEnabled(item: Pick<SystemConfigItem, 'value' | 'boolean_values'>): boolean {
  const trueToken = (item.boolean_values[0] ?? 'true').toLowerCase()
  return item.value.trim().toLowerCase() === trueToken
}

/** 按后端约定的真假字面量产出切换后的新值 */
export function nextBooleanConfigValue(
  item: Pick<SystemConfigItem, 'boolean_values'>,
  enabled: boolean,
): string {
  const [trueToken = 'true', falseToken = 'false'] = item.boolean_values
  return enabled ? trueToken : falseToken
}

/** 多 Key 输入分段计数（与后端 secret_display._SEGMENT_SPLIT 保持一致：换行/逗号/分号） */
export function countMultiKeyEntries(raw: string): number {
  return raw
    .split(/[\r\n,;]+/)
    .map((part) => part.trim())
    .filter(Boolean).length
}

/** 从配置说明中提取 `{placeholder}` 占位符清单，供模板类配置一键插入 */
export function extractTemplatePlaceholders(description: string): string[] {
  const matches = description.match(/\{[a-zA-Z0-9_]+\}/g)
  if (!matches) return []
  return Array.from(new Set(matches))
}

/** 格式化配置最后更新时间 */
export function formatConfigUpdatedAt(iso: string | null): string {
  if (!iso) return ''
  const date = parseISO(iso)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

/** 枚举配置值对应的中文展示文案 */
export function enumOptionLabel(item: SystemConfigItem): string {
  const matched = item.options.find((opt) => opt.value === item.value)
  return matched ? matched.label : item.value
}

/** 按 key 从分组列表反查配置项与其所属分类名 */
export function findConfigEntry(
  groups: ReadonlyArray<SystemConfigGroup>,
  key: string | null,
): { item: SystemConfigItem; label: string } | null {
  if (!key) return null
  for (const group of groups) {
    const found = group.items.find((it) => it.key === key)
    if (found) return { item: found, label: group.label }
  }
  return null
}

/** 抽屉编辑器草稿快照 */
export interface SystemConfigDraftSnapshot {
  value: string
  description: string
  category: string
  is_active: boolean
  is_secret: boolean
}

/** 判断抽屉草稿相对某份服务端配置是否存在未保存改动 */
export function isSystemConfigDraftDirty(
  base: SystemConfigItem,
  draft: SystemConfigDraftSnapshot,
): boolean {
  const valueChanged = base.is_secret ? draft.value.length > 0 : draft.value !== base.value
  const descChanged = !base.description_locked && draft.description !== base.description
  const catChanged = draft.category !== base.category
  const activeChanged = draft.is_active !== base.is_active
  const secretChanged = !base.is_secret && draft.is_secret !== base.is_secret
  return valueChanged || descChanged || catChanged || activeChanged || secretChanged
}

/** 判断同一 key 的服务端配置是否发生实质变更（用于区分「同值刷新」与「外部改动」） */
export function hasSystemConfigServerChanged(
  prev: SystemConfigItem,
  next: SystemConfigItem,
): boolean {
  return (
    prev.value !== next.value ||
    prev.description !== next.description ||
    prev.category !== next.category ||
    prev.is_active !== next.is_active ||
    prev.is_secret !== next.is_secret ||
    prev.updated_at !== next.updated_at ||
    prev.has_value !== next.has_value ||
    prev.masked_display !== next.masked_display ||
    prev.decrypt_failed !== next.decrypt_failed
  )
}

/**
 * 原地替换缓存列表中的单条系统配置：
 * - 同分类命中时返回新对象，省掉一次全表 GET；
 * - 分类变更或目标 key 不在缓存中时返回 null，交由调用方 invalidateQueries 由后端重排。
 */
export function replaceSystemConfigInList(
  data: SystemConfigListResponse,
  updated: SystemConfigItem,
): SystemConfigListResponse | null {
  let matched = false
  let categoryChanged = false

  const nextGroups = data.groups.map((group) => {
    const idx = group.items.findIndex((it) => it.key === updated.key)
    if (idx < 0) return group
    matched = true
    if (group.category !== updated.category) {
      categoryChanged = true
      return group
    }
    const nextItems = group.items.slice()
    nextItems[idx] = updated
    return { ...group, items: nextItems }
  })

  if (!matched || categoryChanged) return null
  return { ...data, groups: nextGroups }
}

/** 校验抽屉中的配置值输入（掩码拦截、数字格式、HTTP(S) URL） */
export function validateConfigFieldValue(item: SystemConfigItem, val: string): string {
  if (val === SECRET_MASK_LITERAL) {
    return '不能把掩码 ****** 作为真实值保存，请填写新值或留空不改。'
  }
  if (item.value_kind === 'number' && val.trim() !== '') {
    if (!/^-?\d+(\.\d+)?$/.test(val.trim())) {
      return '请输入合法数字（例如 465 或 180）。'
    }
  }
  if (item.value_kind === 'url' && val.trim() !== '') {
    try {
      const parsed = new URL(val.trim())
      if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
        return '请输入以 http:// 或 https:// 开头的完整地址。'
      }
    } catch {
      return 'URL 格式不正确，请输入如 https://example.com 的完整地址。'
    }
  }
  return ''
}

/** 计算抽屉草稿相对当前配置的增量 PATCH 载荷 */
export function buildConfigPatchPayload(
  item: SystemConfigItem,
  draft: SystemConfigDraftSnapshot,
): SystemConfigPatchPayload {
  const payload: SystemConfigPatchPayload = {}
  if (item.is_secret) {
    if (draft.value.length > 0) payload.value = draft.value
  } else if (draft.value !== item.value) {
    payload.value = draft.value
  }
  if (!item.description_locked && draft.description !== item.description) {
    payload.description = draft.description
  }
  if (draft.category !== item.category) payload.category = draft.category
  if (draft.is_active !== item.is_active) payload.is_active = draft.is_active
  if (!item.is_secret && draft.is_secret) payload.is_secret = true
  return payload
}
