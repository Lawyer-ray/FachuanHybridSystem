/**
 * 证据明细表单模型单测（node 环境）。
 *
 * 锁的是**请求体形状**：`toPatch` 把空串当「清空」发出去，`toDraft` 把空串归一成
 * undefined（新建时不传这个字段）。两条口径一旦互换，律师点保存看起来成功，实际
 * 要么没清掉旧值、要么把字段写成空串——都不会报错，只能靠这里钉住。
 */
import { describe, expect, it } from 'vitest'

import { fileMetaText, formFromItem, toDraft, toPatch } from './item-form'
import type { ItemForm } from './item-form'
import type { EvidenceItem } from '../../types'

function form(overrides: Partial<ItemForm> = {}): ItemForm {
  return {
    name: '',
    purpose: '',
    evidenceType: '',
    direction: '',
    originalStatus: '',
    originalLocation: '',
    sourceChannel: '',
    threeProperties: {},
    ...overrides,
  }
}

function item(overrides: Partial<EvidenceItem> = {}): EvidenceItem {
  return {
    id: 7,
    order: 1,
    name: '借款合同',
    purpose: '证明借款关系成立',
    file_name: '',
    file_size: 0,
    page_count: 0,
    page_start: null,
    page_end: null,
    page_range_display: '',
    direction: '',
    evidence_type: '',
    original_status: '',
    original_location: '',
    source_channel: '',
    three_properties: {},
    cross_examination: {},
    file_hash: '',
    ocr_chars: 0,
    has_file: false,
    created_at: '2026-01-01 00:00:00',
    updated_at: '2026-01-01 00:00:00',
    ...overrides,
  }
}

describe('toPatch · 局部更新请求体', () => {
  it('空串原样保留（是「清空」，不能归一成 undefined）', () => {
    expect(toPatch(form())).toStrictEqual({
      name: '',
      purpose: '',
      evidence_type: '',
      direction: '',
      original_status: '',
      original_location: '',
      source_channel: '',
      three_properties: {},
    })
  })

  it('文本去首尾空白，枚举与三性原样透传', () => {
    const threeProperties = { authenticity: { opinion: '认可', reason: '原件核对' } }
    const patch = toPatch(form({
      name: '  借款合同  ',
      purpose: ' 证明借款关系成立 ',
      evidenceType: 'documentary',
      direction: 'our',
      originalStatus: 'has_original',
      originalLocation: ' 客户档案盒 3 ',
      sourceChannel: ' 客户提供 ',
      threeProperties,
    }))

    expect(patch).toStrictEqual({
      name: '借款合同',
      purpose: '证明借款关系成立',
      evidence_type: 'documentary',
      direction: 'our',
      original_status: 'has_original',
      original_location: '客户档案盒 3',
      source_channel: '客户提供',
      three_properties: threeProperties,
    })
  })
})

describe('toDraft · 新建请求体', () => {
  it('空串归一成 undefined（后端按「没填」处理）', () => {
    expect(toDraft(form({ name: '借款合同', purpose: '证明借款关系成立' }))).toStrictEqual({
      name: '借款合同',
      purpose: '证明借款关系成立',
      evidence_type: undefined,
      direction: undefined,
      original_status: undefined,
      original_location: undefined,
      source_channel: undefined,
    })
  })

  it('填了的字段去空白后带上，三性不参与新建', () => {
    expect(toDraft(form({
      name: ' 借款合同 ',
      purpose: ' 证明借款关系成立 ',
      evidenceType: 'documentary',
      direction: 'our',
      originalStatus: 'copy_only',
      originalLocation: ' 客户档案盒 3 ',
      sourceChannel: ' 客户提供 ',
    }))).toStrictEqual({
      name: '借款合同',
      purpose: '证明借款关系成立',
      evidence_type: 'documentary',
      direction: 'our',
      original_status: 'copy_only',
      original_location: '客户档案盒 3',
      source_channel: '客户提供',
    })
  })
})

describe('formFromItem · 明细回填表单', () => {
  it('缺项统一成空串（枚举字段也是空串，不是 undefined）', () => {
    expect(formFromItem(item())).toStrictEqual(form({
      name: '借款合同',
      purpose: '证明借款关系成立',
      threeProperties: {},
    }))
  })

  it('已填字段照搬，三性原样透传（同一引用）', () => {
    const threeProperties = { legality: { opinion: '部分认可', reason: '来源存疑' } }
    const formValue = formFromItem(item({
      direction: 'opponent',
      evidence_type: 'electronic',
      original_status: 'electronic',
      original_location: '云端',
      source_channel: '对方提交',
      three_properties: threeProperties,
    }))

    expect(formValue).toStrictEqual(form({
      name: '借款合同',
      purpose: '证明借款关系成立',
      evidenceType: 'electronic',
      direction: 'opponent',
      originalStatus: 'electronic',
      originalLocation: '云端',
      sourceChannel: '对方提交',
      threeProperties,
    }))
    expect(formValue.threeProperties).toBe(threeProperties)
  })
})

describe('fileMetaText · 文件区一行文案', () => {
  it('没有文件时只剩大小占位（0.0B）', () => {
    expect(fileMetaText(item())).toBe('0.0B')
  })

  it('有页码时拼「名称 · N 页 · 大小」', () => {
    expect(fileMetaText(item({ file_name: '借款合同.pdf', page_count: 3, file_size: 1536 }))).toBe('借款合同.pdf · 3 页 · 1.5KB')
  })

  it('页数未知时跳过页码，只留名称与大小', () => {
    expect(fileMetaText(item({ file_name: '扫描件.jpg', page_count: 0, file_size: 2048 }))).toBe('扫描件.jpg · 2.0KB')
  })
})
