/**
 * 「OA 案件详情 → 表单值」的换算规则（纯函数）。
 *
 * 钉的是三件容易错的事：
 * 1. **类型 / 收费方式认不出就给 null**，不猜——猜错的表和空表一样不能用，还看不出错；
 * 2. **金额是字符串**（后端 `_normalize_amount` 回 `"20000.00"`）：转成 number 就该在这一层
 *    显式做，别让调用方拿着字符串去算；
 * 3. **多份卷要挑一份默认的，但不许制造假选择**：内容完全重复的卷合并，剩下的才叫备选。
 */
import { describe, expect, it } from 'vitest'

import type { OaPreviewPayload } from '../../api/oa-link'
import { looksLikeOaCaseNo, looksLikeOaLoginMissing, mapOaPreview, oaFingerprint, rankOaCandidates } from './oa-intake'

function preview(overrides: Partial<OaPreviewPayload> = {}): OaPreviewPayload {
  return {
    guid: '11111111-1111-1111-1111-111111111111',
    detail_url: 'https://ims.example/project/projectView.aspx?keyid=1111',
    case_number: '2026TEST0001',  // privacy-allow：虚构测试夹具（假案号/假案名）
    name: '甲商贸诉乙实业买卖合同纠纷', // privacy-allow 虚构案名
    case_type: 'civil',
    start_date: '2026-01-05',
    case_stage: '一审',
    representation_stages: ['first_trial'],
    client_side: '原告',
    responsible_lawyer: '张三',
    fee_mode: 'FIXED',
    fixed_amount: '20000.00',
    fee_currency: 'CNY',
    custom_terms: '',
    clients: [
      { name: '甲商贸', client_id: 61, client_name: '甲商贸', created: false },
      { name: '乙实业', client_id: null, client_name: '乙实业', created: false },
    ],
    opponents: [{ name: '丙物流', client_id: null, client_name: '丙物流', created: false }],
    co_parties: [{ name: '丁保险', client_id: null, client_name: '丁保险', created: false }],
    third_parties: [],
    auto_create_allowed: true,
    ...overrides,
  }
}

describe('mapOaPreview', () => {
  it('OA 字段整形成表单值：案名 / 类型 / 阶段 / 收费 / 收案日期 / 当事人分阵营', () => {
    const apply = mapOaPreview(preview(), '2026TEST0001')  // privacy-allow：虚构测试夹具（假案号/假案名）

    expect(apply.name).toBe('甲商贸诉乙实业买卖合同纠纷')  // privacy-allow：虚构测试夹具（假案号/假案名）
    expect(apply.caseType).toBe('civil')
    expect(apply.stages).toEqual(['first_trial'])
    expect(apply.feeMode).toBe('FIXED')
    // 金额保持**字符串**：后端回的就是 "20000.00"，这一层不许偷偷转 number
    expect(apply.fixedAmount).toBe('20000.00')
    expect(apply.startDate).toBe('2026-01-05')
    expect(apply.parties).toEqual([
      { name: '甲商贸', role: 'PRINCIPAL', clientId: 61 },
      { name: '乙实业', role: 'PRINCIPAL', clientId: null },
      { name: '丙物流', role: 'OPPOSING', clientId: null },
    ])
    // 合法地位只有三个：同案其他当事人（丁保险）默认不进名册，见文件头第 2 条
    expect(apply.parties.map((party) => party.name)).not.toContain('丁保险')
    expect(apply.unresolved).toBe(2)
  })

  it('认不出的类型 / 收费方式给 null（不猜），阶段为空串数组时也当「没给」', () => {
    const apply = mapOaPreview(
      preview({ case_type: 'unknown-kind', fee_mode: '按小时', representation_stages: [], fixed_amount: null }),
      '2026TEST0001',  // privacy-allow：虚构测试夹具（假案号/假案名）
    )

    expect(apply.caseType).toBeNull()
    expect(apply.feeMode).toBeNull()
    expect(apply.stages).toBeNull()
    expect(apply.fixedAmount).toBe('')
  })

  it('金额回的是数字（历史回包）也吃得下', () => {
    expect(mapOaPreview(preview({ fixed_amount: 1500 }), 'x').fixedAmount).toBe('1500')
  })

  it('OA 没给案名时退回案号，不提交一个空项目名', () => {
    expect(mapOaPreview(preview({ name: '', case_number: '' }), '2026TEST0009').name).toBe('2026TEST0009')  // privacy-allow：虚构测试夹具（假案号/假案名）
  })

  it('客户 tab 与利冲表重复列同一个人 → 名册里只留一条', () => {
    const apply = mapOaPreview(
      preview({
        clients: [
          { name: '甲商贸', client_id: 61, client_name: '甲商贸', created: false },
          { name: '甲商贸', client_id: 61, client_name: '甲商贸', created: false },
          { name: '   ', client_id: null, client_name: '', created: false },
        ],
        opponents: [],
      }),
      '2026TEST0001',  // privacy-allow：虚构测试夹具（假案号/假案名）
    )

    expect(apply.parties).toEqual([{ name: '甲商贸', role: 'PRINCIPAL', clientId: 61 }])
  })
})

describe('rankOaCandidates', () => {
  it('同一案件重复建卷（内容一致）→ 只留一份，不制造假选择', () => {
    const ranked = rankOaCandidates([
      preview({ guid: 'a', start_date: '2026-01-05' }),
      preview({ guid: 'b', start_date: '2026-01-05' }),
    ])

    expect(ranked?.total).toBe(2)
    expect(ranked?.duplicates).toBe(1)
    expect(ranked?.alternatives).toEqual([])
    expect(ranked?.best.guid).toBe('a')
  })

  it('内容不同的多份卷 → 默认取立案日期最新的那份，其余进备选', () => {
    const ranked = rankOaCandidates([
      preview({ guid: 'old', name: '旧卷', start_date: '2024-03-01' }),
      preview({ guid: 'new', name: '新卷', start_date: '2026-02-01' }),
      preview({ guid: 'mid', name: '中间卷', start_date: '2025-06-01' }),
    ])

    expect(ranked?.best.guid).toBe('new')
    expect(ranked?.alternatives.map((row) => row.guid)).toEqual(['mid', 'old'])
    expect(ranked?.duplicates).toBe(0)
  })

  it('都没给立案日期时按「已建档当事人最多」挑（空壳卷不能赢过有主体的卷）', () => {
    const ranked = rankOaCandidates([
      preview({ guid: 'empty', start_date: null, clients: [], opponents: [] }),
      preview({ guid: 'filled', start_date: null }),
    ])

    expect(ranked?.best.guid).toBe('filled')
  })

  it('没有 guid 的候选直接丢掉（回写不了，留着只会让人选到一份无法关联的卷）', () => {
    const ranked = rankOaCandidates([preview({ guid: '' })])
    expect(ranked).toBeNull()
    expect(rankOaCandidates([])).toBeNull()
  })
})

describe('looksLikeOaCaseNo：一个输入框里判断「这是案号还是项目名」', () => {
  it('案号形状认得出（纯 ASCII + 四位数字）', () => {
    for (const value of ['2026CZG0106', '2026TEST0001', 'JTN-2026-001', ' jtn2026/001 ', 'CZG0106']) {  // privacy-allow：虚构测试夹具（假案号/假案名）
      expect(looksLikeOaCaseNo(value)).toBe(true)
    }
  })

  it('项目名不认（含汉字就不可能是 OA 案号）', () => {
    for (const value of ['甲商贸诉乙实业买卖合同纠纷', '2026 年甲商贸诉乙实业', '关于 2026CZG0106 的说明']) {  // privacy-allow：虚构测试夹具（假案号/假案名）
      expect(looksLikeOaCaseNo(value)).toBe(false)
    }
  })

  it('太短 / 没有四位数字 / 太长都不认（误判会拿不存在的案子去敲 OA）', () => {
    for (const value of ['2026', 'abc', '1', '', 'CZG-01', '2026CZG0106'.repeat(3)]) {  // privacy-allow：虚构测试夹具（假案号/假案名）
      expect(looksLikeOaCaseNo(value)).toBe(false)
    }
  })
})

describe('looksLikeOaLoginMissing', () => {
  it('登录态类失败认得出（值得弹扫码窗）', () => {
    for (const message of [
      'OA 登录态已失效',
      '该律师尚未登录律所 OA，需先扫码登录一次',
      'OA 会话无效（详情页跳转登录）',
    ]) {
      expect(looksLikeOaLoginMissing(message)).toBe(true)
    }
  })

  it('VPN / 超时这类不弹扫码窗（弹了也没有下一步）', () => {
    for (const message of ['连接 OA 系统超时，请检查 VPN 是否已连接后重试', 'OA 服务器拒绝连接']) {
      expect(looksLikeOaLoginMissing(message)).toBe(false)
    }
  })
})

describe('oaFingerprint', () => {
  it('只看「案名 + 案号 + 当事人名单」，顺序无关、guid 无关', () => {
    const a = preview({ guid: 'a', clients: [preview().clients[0]!], opponents: [] })
    const b = preview({ guid: 'b', clients: [preview().clients[0]!], opponents: [] })
    expect(oaFingerprint(a)).toBe(oaFingerprint(b))
    expect(oaFingerprint(a)).not.toBe(oaFingerprint(preview()))
  })
})
