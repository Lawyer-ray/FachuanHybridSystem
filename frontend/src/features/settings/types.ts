/**
 * 设置域类型定义：系统状态 + 后端系统配置（SystemConfig）+ 导航分区状态。
 */

export type ConfigValueKind =
  | 'text'
  | 'secret'
  | 'multi_key'
  | 'enum'
  | 'boolean'
  | 'number'
  | 'url'
  | 'template'

export interface SystemConfigOption {
  value: string
  label: string
}

export interface SystemConfigCategoryMeta {
  value: string
  label: string
}

export interface SystemConfigItem {
  key: string
  value: string
  category: string
  description: string
  is_secret: boolean
  is_active: boolean
  has_value: boolean
  value_kind: ConfigValueKind
  options: SystemConfigOption[]
  boolean_values: string[]
  is_multi_key: boolean
  description_locked: boolean
  masked_display: string
  masked_segments: string[]
  value_summary: string
  segment_count: number
  decrypt_failed: boolean
  decrypt_error: string
  updated_at: string | null
}

export interface SystemConfigGroup {
  category: string
  label: string
  items: SystemConfigItem[]
}

export interface SystemConfigListResponse {
  groups: SystemConfigGroup[]
  categories: SystemConfigCategoryMeta[]
}

export interface SystemConfigCreatePayload {
  key: string
  value: string
  category: string
  description: string
  is_secret: boolean
}

export interface SystemConfigPatchPayload {
  value?: string
  category?: string
  description?: string
  is_secret?: boolean
  is_active?: boolean
}

export interface SystemConfigInitDefaultsResult {
  success: boolean
  created_count: number
  created_keys: string[]
}

export interface SystemConfigClearCacheResult {
  success: boolean
  cleared_count: number
}

/** 顶层导航分区：常规与状态 / 账号与安全 / 系统配置（按分类或全部） */
export type SettingsSection = 'general' | 'account' | 'config'

/** 系统配置控制台快捷筛选 */
export type ConfigFilterKind = 'all' | 'unconfigured' | 'secret' | 'inactive' | 'alert'

/** 后端配置分类在左侧栏中的业务归组 */
export type ConfigDomainKey = 'messaging' | 'ai_docs' | 'data_ops' | 'other'
