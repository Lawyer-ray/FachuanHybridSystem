/**
 * evidence/domain 纯函数单测（node 环境）。
 *
 * 这些函数决定律师看到的**数字**：页码区间、文件大小、审计色调、保存按钮该不该亮。
 * 算错不会报错，只会让人照着错的页码去装订卷宗，所以每条口径都在这里钉住。
 */
import { describe, expect, it } from 'vitest'

import {
  auditLabelOf,
  auditToneOf,
  draftFromItem,
  expectedPageRanges,
  formatFileSize,
  groupFindingsByItem,
  isDraftDirty,
  pageRangeText,
  sortItemsByOrder,
} from './domain'
import type { AuditFinding, EvidenceItem } from './types'

/** 明细基线：只写与断言相关的字段，用例用 over 覆盖 */
function item(over: Partial<EvidenceItem> = {}): EvidenceItem {
  return {
    id: 1,
    order: 1,
    name: '借条',
    purpose: '证明借款合意',
    file_name: '借条.pdf',
    file_size: 1024,
    page_count: 2,
    page_start: 1,
    page_end: 2,
    page_range_display: '1-2',
    direction: 'our',
    evidence_type: 'documentary',
    original_status: 'has_original',
    original_location: '卷宗第 3 盒',
    source_channel: '客户提供',
    three_properties: {},
    cross_examination: {},
    ocr_chars: 0,
    file_hash: '',
    has_file: true,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...over,
  }
}

function finding(over: Partial<AuditFinding> = {}): AuditFinding {
  return { code: 'page_gap', severity: 'red', item_id: null, title: '页码断档', detail: '第 3 页缺失', ...over }
}

describe('pageRangeText', () => {
  it('任一端缺值回 -（明细没文件/页数未知）', () => {
    expect(pageRangeText(null, 5)).toBe('-')
    expect(pageRangeText(3, null)).toBe('-')
    expect(pageRangeText(null, null)).toBe('-')
  })

  it('同页只写一个数，跨页写「起-止」', () => {
    expect(pageRangeText(12, 12)).toBe('12')
    expect(pageRangeText(12, 15)).toBe('12-15')
  })
})

describe('formatFileSize', () => {
  it('B / KB / MB 三档，固定一位小数', () => {
    expect(formatFileSize(512)).toBe('512.0B')
    expect(formatFileSize(1536)).toBe('1.5KB')
    expect(formatFileSize(5 * 1024 * 1024)).toBe('5.0MB')
    // 1.3MB 不能被抹成 1MB：律师要判断「是不是同一份扫描件」
    expect(formatFileSize(1363148)).toBe('1.3MB')
  })

  it('0 / 负值 / NaN 回 0.0B，不让脏数据撑破表格', () => {
    expect(formatFileSize(0)).toBe('0.0B')
    expect(formatFileSize(-1)).toBe('0.0B')
    expect(formatFileSize(Number.NaN)).toBe('0.0B')
  })
})

describe('auditToneOf / auditLabelOf', () => {
  const none = { audit_red: 0, audit_yellow: 0 }

  it('无问题 → neutral / 无问题', () => {
    expect(auditToneOf(none)).toBe('neutral')
    expect(auditLabelOf(none)).toBe('无问题')
  })

  it('只有黄色 → yellow / 「3 待确认」', () => {
    const s = { audit_red: 0, audit_yellow: 3 }
    expect(auditToneOf(s)).toBe('yellow')
    expect(auditLabelOf(s)).toBe('3 待确认')
  })

  it('有红色 → red / 「1 需处理」，且红黄都有时红色优先', () => {
    expect(auditToneOf({ audit_red: 1, audit_yellow: 0 })).toBe('red')
    expect(auditLabelOf({ audit_red: 1, audit_yellow: 0 })).toBe('1 需处理')
    expect(auditToneOf({ audit_red: 1, audit_yellow: 3 })).toBe('red')
    expect(auditLabelOf({ audit_red: 1, audit_yellow: 3 })).toBe('1 需处理')
  })
})

describe('sortItemsByOrder / expectedPageRanges', () => {
  it('sortItemsByOrder 返回新数组、不改入参', () => {
    const input = [item({ id: 1, order: 3 }), item({ id: 2, order: 1 })]
    const sorted = sortItemsByOrder(input)
    expect(sorted.map((i) => i.id)).toEqual([2, 1])
    expect(input.map((i) => i.id)).toEqual([1, 2])
    expect(sorted).not.toBe(input)
  })

  it('页码从清单起始页起连续累加（乱序输入也按 order 排）', () => {
    const items = [
      item({ id: 2, order: 2, page_count: 3 }),
      item({ id: 1, order: 1, page_count: 2 }),
    ]
    const ranges = expectedPageRanges(items, 1)
    expect(ranges.get(1)).toEqual({ start: 1, end: 2 })
    expect(ranges.get(2)).toEqual({ start: 3, end: 5 })
  })

  it('page_count 为 0 的条目不占页码、也不推进游标（与后端 audit 同口径）', () => {
    const items = [
      item({ id: 1, order: 1, page_count: 2 }),
      item({ id: 2, order: 2, page_count: 0 }),
      item({ id: 3, order: 3, page_count: 1 }),
    ]
    const ranges = expectedPageRanges(items, 7)
    expect(ranges.has(2)).toBe(false)
    expect(ranges.get(1)).toEqual({ start: 7, end: 8 })
    expect(ranges.get(3)).toEqual({ start: 9, end: 9 })
  })

  it('空清单得到空 Map', () => {
    expect(expectedPageRanges([], 1).size).toBe(0)
  })
})

describe('draftFromItem / isDraftDirty', () => {
  it('draftFromItem 把「未设置」的空串归一成 undefined，其余字段原样带出', () => {
    const draft = draftFromItem(item({ direction: '', original_status: '', original_location: '' }))
    expect(draft).toEqual({
      name: '借条',
      purpose: '证明借款合意',
      evidence_type: 'documentary',
      direction: undefined,
      original_status: undefined,
      original_location: undefined,
      source_channel: '客户提供',
    })
  })

  it('空补丁 / 只把空串换回空串 → 不脏', () => {
    const blank = item({ direction: '', original_location: '' })
    expect(isDraftDirty(blank, {})).toBe(false)
    expect(isDraftDirty(blank, { direction: '', original_location: '' })).toBe(false)
    expect(isDraftDirty(blank, { original_location: undefined })).toBe(false)
  })

  it('改了标量 → 脏', () => {
    expect(isDraftDirty(item(), { name: '借条（补充）' })).toBe(true)
    expect(isDraftDirty(item(), { original_location: '卷宗第 4 盒' })).toBe(true)
    expect(isDraftDirty(item(), { direction: 'opponent' })).toBe(true)
  })

  it('三性逐项比：填了新的意见算脏，同值或全空不算', () => {
    const withProps = item({ three_properties: { authenticity: { opinion: '认可', reason: '' } } })
    expect(isDraftDirty(withProps, { three_properties: { authenticity: { opinion: '认可', reason: '' } } })).toBe(false)
    expect(isDraftDirty(withProps, { three_properties: { authenticity: { opinion: '不认可', reason: '' } } })).toBe(true)
    expect(isDraftDirty(item(), { three_properties: {} })).toBe(false)
  })

  it('质证与三性同口径：同值不脏，不同值脏', () => {
    const withCross = item({ cross_examination: { authenticity: { opinion: '真实性有异议', reason: '无原件' } } })
    expect(
      isDraftDirty(withCross, { cross_examination: { authenticity: { opinion: '真实性有异议', reason: '无原件' } } }),
    ).toBe(false)
    expect(
      isDraftDirty(withCross, { cross_examination: { authenticity: { opinion: '真实性认可', reason: '无原件' } } }),
    ).toBe(true)
    expect(isDraftDirty(item(), { cross_examination: {} })).toBe(false)
    expect(isDraftDirty(item(), { cross_examination: undefined })).toBe(false)
  })
})

describe('groupFindingsByItem', () => {
  it('按 item_id 分组（null = 清单级），组内保持传入顺序', () => {
    const findings = [
      finding({ item_id: 2, severity: 'red', title: '缺原件' }),
      finding({ item_id: null, title: '清单为空' }),
      finding({ item_id: 2, severity: 'yellow', title: '缺证明内容' }),
    ]
    const grouped = groupFindingsByItem(findings)
    expect([...grouped.keys()]).toEqual([2, null])
    expect(grouped.get(2)?.map((f) => f.title)).toEqual(['缺原件', '缺证明内容'])
    expect(grouped.get(null)?.map((f) => f.title)).toEqual(['清单为空'])
  })

  it('空数组得到空 Map', () => {
    expect(groupFindingsByItem([]).size).toBe(0)
  })
})
