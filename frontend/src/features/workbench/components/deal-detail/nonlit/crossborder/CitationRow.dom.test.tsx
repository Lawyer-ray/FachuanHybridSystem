// @vitest-environment jsdom
/**
 * CitationRow：单条外国法引用的展示面。
 *
 * 这些断言原先住在 `ForeignLawVerifyCard.dom.test.tsx` 里，靠「卡片预置 3 条写死
 * 引用」驱动。引用改由律师录入后卡片不再预置任何条目，所以把它们搬到本文件，
 * 直接给 `CitationRow` 造一条 row —— 被测单元本来就只有一个，不再绕卡片。
 *
 * 钉住的是「证据感」那条底线：
 * - 成功时显示原文 + 出处 + 耗时；
 * - 合议结论必须显示：支持 / 矛盾 / 原文未提及三种文案不同，**不可混为「已判定」一个标**；
 * - `adjudicated` 但无结论 = 判定器未形成多数，不能冒充「待判断层」（会让人去白等）；
 * - `needs_human` 时必须把 review_reasons 摆出来（只给绿灯等于隐藏风险）；
 * - 失败时显示原因；时效告警不能藏。
 */
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { CitationRow, type ForeignLawRow } from './CitationRow'
import type { ForeignLawVerifyResult, ThaiLawCitation } from './foreign-law-api'

const CITATION: ThaiLawCitation = {
  article: '第三条 租金',
  lawName: '民商法典',
  section: '538',
  claim: '单方将 CPI 全额转嫁缺乏对价平衡',
}

function okResult(over: Record<string, unknown> = {}): ForeignLawVerifyResult {
  return {
    ok: true,
    law_title: 'Civil and Commercial Code of Thailand',
    section_number: '538',
    section_text: 'Section text from BARLC',
    total_ms: 7000,
    ...over,
  } as ForeignLawVerifyResult
}

const row = (over: Partial<ForeignLawRow<ForeignLawVerifyResult>> = {}): ForeignLawRow<ForeignLawVerifyResult> => ({
  citation: CITATION,
  state: 'done',
  result: okResult(),
  ms: 7000,
  ...over,
})

describe('成功路径', () => {
  it('显示原文、出处与耗时', () => {
    render(<CitationRow row={row()} />)
    expect(screen.getByText('已取到原文')).toBeTruthy()
    expect(screen.getByText('Section text from BARLC')).toBeTruthy()
    expect(screen.getByText('BARLC 返回原文')).toBeTruthy()
    expect(screen.getByText(CITATION.article)).toBeTruthy()
    expect(screen.getByText(`合同主张：${CITATION.claim}`)).toBeTruthy()
  })

  it('needs_model_judgement 时标「待判断层比对」（不假装结论已定）', () => {
    render(<CitationRow row={row({ result: okResult({ needs_model_judgement: true }) })} />)
    expect(screen.getByText('待判断层比对')).toBeTruthy()
  })

  it('合议给出「支持」时显示结论标签（不再提示待比对）', () => {
    render(
      <CitationRow
        row={row({ result: okResult({ verdict: '支持', adjudicated: true, agreement: 1, needs_model_judgement: false }) })}
      />,
    )
    expect(screen.getByText('条文支持该主张')).toBeTruthy()
    expect(screen.queryByText('待判断层比对')).toBeNull()
  })

  it('「原文未提及」与「支持」用不同文案（不得读反）', () => {
    render(<CitationRow row={row({ result: okResult({ verdict: '原文未提及', adjudicated: true }) })} />)
    expect(screen.getByText('条文未涉及该主张')).toBeTruthy()
    expect(screen.queryByText('条文支持该主张')).toBeNull()
  })

  it('逐要件判定与一致度都渲染（律师问「哪一项没依据」时看这里）', () => {
    render(
      <CitationRow
        row={row({
          result: okResult({
            verdict: '原文未提及',
            adjudicated: true,
            agreement: 2 / 3,
            needs_human: true,
            review_reasons: ['部分要件在条文中没有对应表述，建议逐项核对'],
            elements: [
              { statement: '租赁合同必须采用书面形式', verdict: '支持' },
              { statement: '租赁合同必须经公证', verdict: '原文未提及' },
            ],
          }),
        })}
      />,
    )
    expect(screen.getByText('逐要件判定')).toBeTruthy()
    expect(screen.getByText('租赁合同必须经公证')).toBeTruthy()
    expect(screen.getByText('一致度 67%')).toBeTruthy()
    expect(screen.getByText('需人工复核')).toBeTruthy()
    expect(screen.getByText('· 部分要件在条文中没有对应表述，建议逐项核对')).toBeTruthy()
  })

  it('合议跑过但弃权时显示「判定器未形成多数」，不是「待判断层比对」', () => {
    render(
      <CitationRow
        row={row({ result: okResult({ verdict: '待判定', adjudicated: true, unconfirmed: true, needs_human: true }) })}
      />,
    )
    expect(screen.getByText('判定器未形成多数')).toBeTruthy()
    expect(screen.queryByText('待判断层比对')).toBeNull()
  })

  it('时效告警与非空时必须展示（生效日晚于引用时点这类问题不能藏起来）', () => {
    render(
      <CitationRow
        row={row({
          result: okResult({
            verdict: '支持',
            adjudicated: true,
            effective_date: '2020-01-01',
            version_warnings: ['该法生效日 2020-01-01 晚于引用时点 2019-06-01，当时尚未生效'],
            source_url: 'https://barlc.swupl.edu.cn/Detail?dbID=9&dbName=LAW&sysID=538',
          }),
        })}
      />,
    )
    expect(screen.getByText('生效版本提示')).toBeTruthy()
    expect(screen.getByText('· 该法生效日 2020-01-01 晚于引用时点 2019-06-01，当时尚未生效')).toBeTruthy()
    expect(screen.getByText('原站打开')).toBeTruthy()
  })

  it('有 trace 时渲染 MCP 调用轨迹（看得出真连了 BARLC）', () => {
    render(
      <CitationRow
        row={row({
          result: okResult({
            trace: [
              { name: 'asean_law_login', detail: '登录 BARLC', ok: true, result: 'token ok', ms: 900 },
              { name: 'asean_law_fetch', detail: '取正文', ok: false, result: 'timeout', ms: 6000 },
            ],
          }),
        })}
      />,
    )
    expect(screen.getByText('MCP 调用过程')).toBeTruthy()
    expect(screen.getByText('asean_law_login')).toBeTruthy()
    expect(screen.getByText('登录 BARLC')).toBeTruthy()
    expect(screen.getByText('token ok')).toBeTruthy()
    expect(screen.getByText('timeout')).toBeTruthy()
  })
})

describe('失败路径', () => {
  it('ok=false 时标「未核验」并显示 reason', () => {
    render(<CitationRow row={row({ state: 'fail', result: undefined, error: 'BARLC 未收录该条文' })} />)
    expect(screen.getByText('未核验')).toBeTruthy()
    expect(screen.getByText('BARLC 未收录该条文')).toBeTruthy()
  })
})

describe('查询中', () => {
  it('running 时给出等待态（接口 6–8 秒，不能让律师以为卡死）', () => {
    render(<CitationRow row={row({ state: 'running', result: undefined })} />)
    expect(screen.getByText(CITATION.article)).toBeTruthy()
    expect(screen.queryByText('已取到原文')).toBeNull()
  })
})
