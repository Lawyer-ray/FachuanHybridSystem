// @vitest-environment jsdom
/**
 * 「回传件核对」历史卡里的一行（jsdom）：文书名 + 结论 + 已处置徽标 + 覆盖率 + 发现项。
 *
 * 历史卡和待裁决清单长得像，但**回答的是不同问题**：那边是「现在还有几件等我裁」，
 * 这边是「过去核过什么、结论怎么被翻过来的」。所以这一行的三处口径必须单独钉住：
 *
 * 1. **已采纳 / 已退回必须贴在行上**。后端给了 `last_decision_action` 之前，历史卡
 *    曾按「状态是 changed」在底部挂「去处理」入口，律师点过去在待裁决清单里根本
 *    找不到它（已经裁过了）——比没有入口更糟。行内徽标是这个问题的正解，掉了就复发。
 * 2. **折叠的发现项是按钮，不是一句灰字**。写死成纯文字时，律师会以为这件就两处
 *    问题（真机验收时那一行正是六处异常的入口）。
 * 3. **纯覆盖度提示不装成按钮**（没有「哪里不一样」可看），而只有一侧有值的差异
 *    仍要能点开——「客户把这一项删了」也是要看画面对照的。
 */
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { CaseRunRow } from './CaseRunRow'
import type { VerifyRunOut } from './api'

type Finding = VerifyRunOut['findings'][number]

function finding(over: Partial<Finding> = {}): Finding {
  return {
    kind: 'field',
    code: 'amount_changed',
    title: '借款金额被改',
    severity: 'red',
    detail: '',
    expected: '100000',
    actual: '120000',
    page: 2,
    ...over,
  }
}

function runOf(over: Partial<VerifyRunOut> = {}): VerifyRunOut {
  return {
    id: 3,
    artifact_id: 9,
    case_id: 7,
    case_name: '张三诉李四借款纠纷',
    last_decision_action: '',
    last_decision_at: null,
    doc_type: '起诉状',
    state: 'changed',
    state_label: '检出问题',
    tier: 1,
    inbound_file_name: '起诉状-回传.pdf',
    inbound_sha256: 'sha',
    page_count: 10,
    findings: [finding()],
    coverage: { pages_total: 10, pages_with_text: 10, pages_no_text: 0 },
    created_at: '2026-11-24T10:00:00+08:00',
    ...over,
  }
}

describe('CaseRunRow：已处置徽标', () => {
  it('采纳过的行标「已采纳」（律师要能看出这件结论被认了）', () => {
    render(<CaseRunRow run={runOf({ last_decision_action: 'accept' })} />)

    expect(screen.getByText('已采纳')).toBeTruthy()
    expect(screen.queryByText('已退回')).toBeNull()
  })

  it('退回重签的行标「已退回」，与采纳是两种不同处置', () => {
    render(<CaseRunRow run={runOf({ last_decision_action: 'reject' })} />)

    expect(screen.getByText('已退回')).toBeTruthy()
    expect(screen.queryByText('已采纳')).toBeNull()
  })

  it('还没裁决的行两个徽标都不出现（默认不给自己加戏）', () => {
    render(<CaseRunRow run={runOf({ last_decision_action: '' })} />)

    expect(screen.queryByText('已采纳')).toBeNull()
    expect(screen.queryByText('已退回')).toBeNull()
  })
})

describe('CaseRunRow：发现项的可折叠清单', () => {
  it('默认只摊 2 条，其余折成「还有 N 条未显示」（一行还要放结论/时间/覆盖率）', () => {
    render(
      <CaseRunRow
        run={runOf({
          findings: [
            finding({ code: 'a', title: '第 1 处不同' }),
            finding({ code: 'b', title: '第 2 处不同' }),
            finding({ code: 'c', title: '第 3 处不同' }),
            finding({ code: 'd', title: '第 4 处不同' }),
          ],
        })}
      />,
    )

    expect(screen.getByText('第 1 处不同')).toBeTruthy()
    expect(screen.getByText('第 2 处不同')).toBeTruthy()
    expect(screen.queryByText('第 3 处不同')).toBeNull()
    expect(screen.getByRole('button', { name: '还有 2 条未显示' })).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '还有 2 条未显示' }))
    // 点开后剩下的全摊出来，提示自己消失（否则数字会变成「还有 0 条」）
    expect(screen.getByText('第 3 处不同')).toBeTruthy()
    expect(screen.getByText('第 4 处不同')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /还有 \d+ 条未显示/ })).toBeNull()
  })

  it('纯覆盖度提示（两侧都没值）不装成按钮：点了什么也不会发生', () => {
    render(
      <CaseRunRow
        run={runOf({
          findings: [finding({ code: 'page_no_text', title: '第 5 页无文本层', severity: 'gray', expected: '', actual: '' })],
        })}
      />,
    )

    expect(screen.getByText('第 5 页无文本层')).toBeTruthy()
    expect(screen.queryByRole('button')).toBeNull()
    expect(screen.queryByText('看差异')).toBeNull()
  })

  it('只有客户回传一侧有值（客户新增/我方基线为空）仍然可点开对照，摘要写「（空）」', () => {
    render(
      <CaseRunRow run={runOf({ findings: [finding({ title: '新增了一段诉请', expected: '', actual: '第三项：给付利息' })] })} />,
    )

    expect(screen.getByText('（空） → 第三项：给付利息')).toBeTruthy()
    fireEvent.click(screen.getByRole('button'))
    expect(screen.getByTestId('finding-diff')).toBeTruthy()
  })

  it('页码缺失的发现项照样渲染（key 不能依赖 page 一定有值）', () => {
    render(<CaseRunRow run={runOf({ findings: [finding({ title: '整份文书未通过核验', page: null })] })} />)

    expect(screen.getByText('整份文书未通过核验')).toBeTruthy()
    fireEvent.click(screen.getByRole('button'))
    expect(screen.queryByText(/第 \d+ 页/)).toBeNull()
  })

  it('同一时刻只开一条对照：点第二条时第一条自动收起（一行里开两条就得来回滚着比）', () => {
    render(
      <CaseRunRow
        run={runOf({
          findings: [finding({ code: 'a', title: '第一处不同' }), finding({ code: 'b', title: '第二处不同' })],
        })}
      />,
    )

    const [first, second] = screen.getAllByRole('button')
    fireEvent.click(first!)
    expect(first!.getAttribute('aria-expanded')).toBe('true')

    fireEvent.click(second!)
    expect(second!.getAttribute('aria-expanded')).toBe('true')
    expect(first!.getAttribute('aria-expanded')).toBe('false')

    // 再点同一条 = 收起（按钮是开关，不是只管开）
    fireEvent.click(second!)
    expect(second!.getAttribute('aria-expanded')).toBe('false')
  })
})
