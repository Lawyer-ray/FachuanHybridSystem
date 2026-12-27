import { describe, expect, it } from 'vitest'

import type { WorkbenchDeal } from '../../../types'
import { crumbName, deadlineChipClasses, deadlineChipView, headerMetaParts } from './header-domain'

function makeDeal(over: Partial<WorkbenchDeal> = {}): WorkbenchDeal {
  return {
    id: 7,
    lit: true,
    caseType: 'civil',
    client: '某银行与某公司金融借款合同纠纷诉讼委托合同',
    ctype: '民商事',
    no: '',
    amount: '¥50,000',
    amountNum: 50000,
    fee: '半风险',
    from: '',
    to: '',
    daysLeft: null,
    status: 'active',
    statusLabel: '在办',
    specified: '',
    isFiled: true,
    filingNo: '2025_MS_HT_0031',
    oaUrl: '',
    oaGuid: '',
    customTerms: '',
    parties: { client: '某银行', other: '某公司' },
    partiesAll: [
      { name: '某银行', role: '委托人', idno: '', legalRep: '', phone: '', address: '', ours: true },
      { name: '某公司', role: '对方当事人', idno: '', legalRep: '', phone: '', address: '', ours: false },
      { name: '某五金', role: '对方当事人', idno: '', legalRep: '', phone: '', address: '', ours: false },
    ],
    team: [],
    primaryPhone: '',
    caseCount: 2,
    work: [],
    riskRate: 8,
    stages: [],
    primary: '黄崧',
    lawFirm: '',
    totalReceived: '¥50,000',
    totalInvoiced: null,
    unpaid: null,
    payments: [],
    payRecords: [],
    supps: [],
    ...over,
  }
}

describe('页头', () => {
  it('headerMetaParts：类型/状态加粗，建档尾随；我方→对方与主办不再出现在页头（右栏卡已展示）', () => {
    expect(headerMetaParts(makeDeal())).toEqual([
      { v: '民商事', strong: true },
      { v: '在办', strong: true },
      { k: '建档', v: '2025_MS_HT_0031' },
    ])
  })

  it('headerMetaParts：没有建档号只剩类型与状态', () => {
    const parts = headerMetaParts(makeDeal({ partiesAll: [], filingNo: '', primary: '' }))
    expect(parts).toEqual([{ v: '民商事', strong: true }, { v: '在办', strong: true }])
  })

  it('crumbName：超 18 字截断加省略号，短名原样', () => {
    expect(crumbName('短短的名字')).toBe('短短的名字')
    const long = '某市公路工程质量检测有限责任公司诉广东某交通投资有限公司及第三人某混凝土公司执行异议之诉一案'
    expect(crumbName(long)).toBe('某市公路工程质量检测有限责任公司诉广…')
    expect(crumbName(long).length).toBe(19)
  })

  it('deadlineChipView：overdue/today/soon3/soon7 输出文案与读屏全名，later 与 null 不占位', () => {
    const base = { id: 'r1', due: '2026-10-18', content: '开庭审理' }
    expect(deadlineChipView({ ...base, days: -2, tone: 'overdue' })).toEqual({
      tone: 'overdue',
      days: -2,
      text: '已逾期 2 天：开庭审理',
      ariaLabel: '开庭审理，2026-10-18，已逾期 2 天',
    })
    expect(deadlineChipView({ ...base, days: 0, tone: 'today' })).toMatchObject({
      text: '今天到期：开庭审理',
      ariaLabel: '开庭审理，2026-10-18，今天到期',
    })
    expect(deadlineChipView({ ...base, days: 3, tone: 'soon3' })).toMatchObject({
      text: '3 天后到期：开庭审理',
      ariaLabel: '开庭审理，2026-10-18，3 天后',
    })
    // 正文只截断到 12 字，读屏与 title 保留完整名
    const longContent = '提交补充代理意见书并附全部证据材料清单'
    expect(deadlineChipView({ ...base, content: longContent, days: 5, tone: 'soon7' })).toMatchObject({
      text: '5 天后到期：提交补充代理意见书并附全…',
      ariaLabel: `${longContent}，2026-10-18，5 天后`,
    })
    expect(deadlineChipView({ ...base, days: 9, tone: 'later' })).toBeNull()
    expect(deadlineChipView(null)).toBeNull()
  })

  it('deadlineChipClasses：颜色 + 形状双通道，overdue 虚线圈红、today/soon3 实点、soon7 空心环中性', () => {
    expect(deadlineChipClasses('overdue').box).toContain('text-status-red-fg')
    expect(deadlineChipClasses('overdue').dot).toContain('border-dashed')
    expect(deadlineChipClasses('today').box).toContain('text-status-red-fg')
    expect(deadlineChipClasses('today').dot).toBe('bg-status-red')
    expect(deadlineChipClasses('soon3').box).toContain('text-status-yellow-fg')
    expect(deadlineChipClasses('soon7').box).toContain('text-muted-foreground')
    expect(deadlineChipClasses('soon7').dot).toContain('border-muted-foreground')
  })
})
