/**
 * settings domain 纯函数单测（node 环境）。
 */
import { describe, expect, it } from 'vitest'
import {
  computeConfigStats,
  countMultiKeyEntries,
  extractTemplatePlaceholders,
  filterConfigGroups,
  hasSystemConfigServerChanged,
  isBooleanConfigEnabled,
  isSystemConfigDraftDirty,
  nextBooleanConfigValue,
  organizeSidebarDomains,
  replaceSystemConfigInList,
} from './domain'
import type { SystemConfigGroup, SystemConfigItem, SystemConfigListResponse } from './types'

function makeItem(overrides: Partial<SystemConfigItem> = {}): SystemConfigItem {
  return {
    key: 'TEST_KEY',
    value: 'val',
    category: 'general',
    description: '说明',
    is_secret: false,
    is_active: true,
    has_value: true,
    value_kind: 'text',
    options: [],
    boolean_values: [],
    is_multi_key: false,
    description_locked: false,
    masked_display: '',
    masked_segments: [],
    value_summary: '',
    segment_count: 0,
    decrypt_failed: false,
    decrypt_error: '',
    updated_at: null,
    ...overrides,
  }
}

const GROUPS: SystemConfigGroup[] = [
  {
    category: 'feishu',
    label: '飞书配置',
    items: [
      makeItem({ key: 'FEISHU_APP_ID', category: 'feishu', value: 'cli_123', has_value: true }),
      makeItem({
        key: 'FEISHU_APP_SECRET',
        category: 'feishu',
        value: '******',
        is_secret: true,
        has_value: false,
        value_kind: 'secret',
      }),
    ],
  },
  {
    category: 'ocr',
    label: 'OCR 服务配置',
    items: [
      makeItem({
        key: 'OCR_JUDGE_ENABLED',
        category: 'ocr',
        value: '1',
        value_kind: 'boolean',
        boolean_values: ['1', '0'],
      }),
      makeItem({
        key: 'PADDLEOCR_API_TOKEN',
        category: 'ocr',
        value: '******',
        is_secret: true,
        is_active: false,
        decrypt_failed: true,
        decrypt_error: '密钥不匹配',
        value_kind: 'multi_key',
        is_multi_key: true,
      }),
    ],
  },
  {
    category: 'legacy_custom',
    label: 'legacy_custom（未知分类）',
    items: [makeItem({ key: 'LEGACY_X', category: 'legacy_custom', value: 'abc' })],
  },
]

describe('computeConfigStats', () => {
  it('准确汇总总数、已配置、未配置、敏感项、禁用与解密异常数', () => {
    expect(computeConfigStats(GROUPS)).toEqual({
      total: 5,
      configured: 4,
      unconfigured: 1,
      secretCount: 2,
      inactiveCount: 1,
      alertCount: 1,
    })
  })
})

describe('organizeSidebarDomains', () => {
  it('按业务领域归组，并将未登记的脏分类归入「其他分类」不遗漏', () => {
    const buckets = organizeSidebarDomains(GROUPS)
    expect(buckets.map((b) => b.key)).toEqual(['messaging', 'ai_docs', 'other'])
    expect(buckets[0]?.groups.map((g) => g.category)).toEqual(['feishu'])
    expect(buckets[1]?.groups.map((g) => g.category)).toEqual(['ocr'])
    expect(buckets[2]?.groups.map((g) => g.category)).toEqual(['legacy_custom'])
  })
})

describe('filterConfigGroups', () => {
  it('支持多词搜索（键名 / 中文说明 / 分类名）且不搜敏感项掩码', () => {
    const byKey = filterConfigGroups(GROUPS, { activeCategory: null, filter: 'all', query: 'feishu secret' })
    expect(byKey).toHaveLength(1)
    expect(byKey[0]?.items.map((i) => i.key)).toEqual(['FEISHU_APP_SECRET'])

    const noMaskMatch = filterConfigGroups(GROUPS, { activeCategory: null, filter: 'all', query: '******' })
    expect(noMaskMatch).toHaveLength(0)
  })

  it('支持状态筛选（未设置 / 敏感 / 已禁用 / 异常）与单分类过滤', () => {
    expect(
      filterConfigGroups(GROUPS, { activeCategory: null, filter: 'unconfigured', query: '' }).flatMap((g) =>
        g.items.map((i) => i.key),
      ),
    ).toEqual(['FEISHU_APP_SECRET'])

    expect(
      filterConfigGroups(GROUPS, { activeCategory: 'ocr', filter: 'alert', query: '' }).flatMap((g) =>
        g.items.map((i) => i.key),
      ),
    ).toEqual(['PADDLEOCR_API_TOKEN'])
  })
})

describe('boolean & multi-key & template helpers', () => {
  it('布尔辅助函数兼容 true/false 与 1/0 两种字面量', () => {
    expect(isBooleanConfigEnabled({ value: '1', boolean_values: ['1', '0'] })).toBe(true)
    expect(isBooleanConfigEnabled({ value: '0', boolean_values: ['1', '0'] })).toBe(false)
    expect(nextBooleanConfigValue({ boolean_values: ['1', '0'] }, true)).toBe('1')
    expect(nextBooleanConfigValue({ boolean_values: ['true', 'false'] }, false)).toBe('false')
  })

  it('多 Key 计数支持换行、逗号与分号分隔并忽略空段', () => {
    expect(countMultiKeyEntries('key1\nkey2, key3; key4\n\n')).toBe(4)
    expect(countMultiKeyEntries('   ')).toBe(0)
  })

  it('从配置说明中提取去重后的模板占位符', () => {
    expect(
      extractTemplatePlaceholders('可用占位符：{title}=标题, {case_name}=案件名, 示例：{title}（{case_name}）_{date}'),
    ).toEqual(['{title}', '{case_name}', '{date}'])
  })
})

describe('replaceSystemConfigInList & draft helpers', () => {
  const listData: SystemConfigListResponse = {
    groups: GROUPS,
    categories: [
      { value: 'feishu', label: '飞书配置' },
      { value: 'ocr', label: 'OCR 服务配置' },
    ],
  }

  it('同分类 PATCH 原地替换条目且不修改原数组；跨分类或缺失键返回 null 交由外部重拉', () => {
    const updated = makeItem({
      key: 'OCR_JUDGE_ENABLED',
      category: 'ocr',
      value: '0',
      value_kind: 'boolean',
      boolean_values: ['1', '0'],
    })
    const next = replaceSystemConfigInList(listData, updated)
    expect(next).not.toBeNull()
    expect(next?.groups[1]?.items[0]?.value).toBe('0')
    expect(listData.groups[1]?.items[0]?.value).toBe('1')
    // 未受影响的分组保持原引用
    expect(next?.groups[0]).toBe(listData.groups[0])

    // 跨分类返回 null
    const moved = makeItem({ key: 'OCR_JUDGE_ENABLED', category: 'feishu', value: '0' })
    expect(replaceSystemConfigInList(listData, moved)).toBeNull()

    // 缺失键返回 null
    const unknown = makeItem({ key: 'NON_EXISTENT_KEY', category: 'ocr', value: 'x' })
    expect(replaceSystemConfigInList(listData, unknown)).toBeNull()
  })

  it('准确识别服务端配置变化与草稿脏状态', () => {
    const base = makeItem({ key: 'K', value: 'v1', description: 'd1', updated_at: '2026-12-28T08:00:00Z' })
    const sameClone = { ...base }
    expect(hasSystemConfigServerChanged(base, sameClone)).toBe(false)
    expect(hasSystemConfigServerChanged(base, { ...base, value: 'v2' })).toBe(true)

    expect(
      isSystemConfigDraftDirty(base, {
        value: 'v1',
        description: 'd1',
        category: 'general',
        is_active: true,
        is_secret: false,
      }),
    ).toBe(false)
    expect(
      isSystemConfigDraftDirty(base, {
        value: 'v2',
        description: 'd1',
        category: 'general',
        is_active: true,
        is_secret: false,
      }),
    ).toBe(true)
  })
})
