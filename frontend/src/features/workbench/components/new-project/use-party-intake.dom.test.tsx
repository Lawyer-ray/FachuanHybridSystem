// @vitest-environment jsdom
/**
 * 多当事人识别状态机（`usePartyIntake`）：去重、enrich 只对未命中非自然人且
 * source_indexes 合并正确、matched_existing 带 clientId、enrich 抛错仍展示。
 */
import { act, renderHook, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { EnrichPartiesResult, EnrichPartyInput } from '@/lib/enterprise-lookup'

import type { IntakePartyAnalyzeResult } from '../../api/intake'
import { buildPartyIntakeRows, sideOf, usePartyIntake } from './use-party-intake'

const party = (over: Record<string, unknown> = {}) => ({
  name: '某甲公司',
  raw_status: '原告',
  legal_status: 'plaintiff',
  orig_legal_status: '',
  kind: 'legal',
  credit_code: '',
  address: '',
  legal_representative: '',
  agents: [],
  suggested_side: 'principal',
  source_quote: '',
  confidence: 0.8,
  match_kind: 'none',
  client_id: null,
  client_label: '',
  ...over,
})

const RESULT: IntakePartyAnalyzeResult = {
  verdict: {
    document_kind: 'judgment',
    court_name: '',
    case_number: '',
    case_type_hint: '',
    trial_level_hint: '',
    parties: [] as never,
    warnings: [],
  },
  document: {
    filename: '判决书.png',
    extraction_method: 'ocr',
    char_count: 100,
    review_flags: [],
    analyzed_at: '',
  },
  warnings: [],
  model: '测试模型',
}

function resultWith(parties: ReturnType<typeof party>[]): IntakePartyAnalyzeResult {
  return { ...RESULT, verdict: { ...RESULT.verdict, parties: parties as never } }
}

const file = () => new File(['x'], '判决书.png', { type: 'image/png' })

describe('buildPartyIntakeRows', () => {
  it('unknown 作为 PRINCIPAL 占位并明确标「手选」，opposing/principal 按明确建议映射', () => {
    expect(sideOf('unknown')).toBe('PRINCIPAL')
    expect(sideOf('opposing')).toBe('OPPOSING')
    expect(sideOf('principal')).toBe('PRINCIPAL')

    const rows = buildPartyIntakeRows(
      resultWith([
        party({ name: '测试自然人', kind: 'natural', suggested_side: 'unknown' }),
      ]),
    )
    expect(rows[0]).toMatchObject({ side: 'PRINCIPAL', sideManual: true })
  })

  it('批内同名（trim+去空白）只保留首行，已知建议按映射落身份', () => {
    const rows = buildPartyIntakeRows(
      resultWith([
        party({ name: ' 某甲公司 ' }),
        party({ name: '某 甲公司' }),
        party({ name: '测试自然人', kind: 'natural', suggested_side: 'unknown' }),
      ]),
    )
    expect(rows.map((r) => r.name)).toEqual(['某甲公司', '测试自然人'])
    expect(rows[1]).toMatchObject({ side: 'PRINCIPAL', archiveKind: 'natural', sideManual: true })
  })
})

describe('usePartyIntake', () => {
  it('enrich 只对未命中非自然人调用，matched_existing 行带 clientId，enriched 预填并标来源', async () => {
    const enrich = vi.fn(
      async (_parties: EnrichPartyInput[]): Promise<EnrichPartiesResult> => ({
        provider: '企查查',
        total: 2,
        items: [
          {
            name: '某乙公司',
            entity_type: 'legal',
            outcome: 'matched_existing',
            matched: false,
            reason: '',
            matched_existing: true,
            match_kind: 'exact_name',
            client_id: 88,
            client_label: '某乙有限公司',
            existing: null,
            provider: '',
            company_id: '',
            company_name: '',
            credit_code: '',
            address: '',
            legal_representative: '',
            enterprise_type: '',
            status: '',
            prefill: null,
            candidates: [],
            // 同名去重：source_indexes 回指两条原始下标
            source_indexes: [0, 2],
          },
          {
            name: '某丙公司',
            entity_type: 'legal',
            outcome: 'enriched',
            matched: true,
            reason: '',
            matched_existing: false,
            match_kind: '',
            client_id: null,
            client_label: '',
            existing: null,
            provider: '企查查',
            company_id: 'c1',
            company_name: '某丙公司',
            credit_code: 'TESTCODE0002',
            address: '测试地址 2 号',
            legal_representative: '测试代表人',
            enterprise_type: '',
            status: '',
            prefill: null,
            candidates: [],
            source_indexes: [1],
          },
        ],
      }),
    )
    const { result } = renderHook(() => usePartyIntake({ enrich }))

    act(() =>
      result.current.start(
        resultWith([
          party({ name: '已建档甲', match_kind: 'exact_id', client_id: 7, client_label: '已建档甲' }),
          party({ name: '某乙公司' }),
          party({ name: '某乙公司' }),
          party({ name: '某丙公司' }),
          party({ name: '测试自然人', kind: 'natural' }),
        ]),
        file(),
      ),
    )

    expect(enrich).toHaveBeenCalledTimes(1)
    // 已有档案（exact_id）与自然人不送 enrich；批内去重后只送两条
    expect(enrich.mock.calls[0]![0].map((p) => p.name)).toEqual(['某乙公司', '某丙公司'])

    await waitFor(() => expect(result.current.enriching).toBe(false))
    const byName = Object.fromEntries((result.current.rows ?? []).map((r) => [r.name, r]))
    expect(byName['已建档甲']).toMatchObject({ archiveKind: 'existing', clientId: 7 })
    expect(byName['某乙公司']).toMatchObject({ archiveKind: 'existing', clientId: 88, clientLabel: '某乙有限公司' })
    expect(byName['某丙公司']).toMatchObject({
      archiveKind: 'enriched',
      provider: '企查查',
      idNumber: 'TESTCODE0002',
      address: '测试地址 2 号',
      legalRepresentative: '测试代表人',
    })
    expect(byName['测试自然人']).toMatchObject({ archiveKind: 'natural' })
  })

  it('enrich 抛错不阻塞预览：行保持 not_found 可手动填', async () => {
    const enrich = vi.fn().mockRejectedValue(new Error('超时'))
    const { result } = renderHook(() => usePartyIntake({ enrich }))
    act(() => result.current.start(resultWith([party({ name: '某乙公司' })]), file()))

    await waitFor(() => expect(result.current.enriching).toBe(false))
    expect(result.current.rows).toHaveLength(1)
    expect(result.current.rows![0]).toMatchObject({ archiveKind: 'not_found', included: true })
  })

  it('确认只交纳入行，带身份与透传字段带出', () => {
    const onConfirm = vi.fn()
    const { result } = renderHook(() => usePartyIntake({ onConfirm }))
    act(() =>
      result.current.start(
        resultWith([
          party({ name: '某甲公司', suggested_side: 'opposing', raw_status: '被告' }),
          party({ name: '测试自然人', kind: 'natural' }),
        ]),
        file(),
      ),
    )
    // 首行取消纳入
    act(() => result.current.toggle(result.current.rows![0]!.id, false))
    expect(result.current.selectedCount).toBe(1)
    act(() => result.current.confirm())
    expect(onConfirm).toHaveBeenCalledWith([
      {
        name: '测试自然人',
        role: 'PRINCIPAL',
        clientId: null,
        entityType: 'natural',
        idNumber: '',
        address: '',
        legalRepresentative: '',
      },
    ])
    expect(result.current.rows).toBeNull()
  })
})
