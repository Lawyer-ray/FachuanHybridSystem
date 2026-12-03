// @vitest-environment jsdom
/**
 * 一条发现项怎么念给律师看（jsdom）：档位徽标 + `A → B` 摘要 + 点开后的并排对照。
 *
 * 单独测这个文件而不是只经 `PendingRuns` / `CaseRunRow` 间接渲染，是因为这里有三处
 * 「说错就会让律师做出错误处置」的文案，它们在整页测试里都被别的东西盖住了：
 *
 * 1. **「（未改动）」与「（空）」必须分开说**。两侧值一样时写「（空）」或在对照里
 *    画红框，等于告诉律师「客户动了这一项」——而实际上什么都没改；反过来整项被客户
 *    删掉却写「未改动」，律师会以为客户原样签回。这两种都是把「不用管」错报成
 *    「要处置」，是最贵的误报。
 * 2. **纯数值差异整颗圈**。「26,928.87 → 20,000.00」夹逼会把公共的「2」当公共前缀，
 *    红框从「6,928.87」才起头，看起来像框断了（`diff-pair.ts` 文件头写的就是这个
 *    真机翻车）。所以数值档单独钉：红框里必须是整颗数字。
 * 3. **两侧都没值就不出对照面板**。纯覆盖度提示（如「第 5 页无文本层」）没有
 *    「哪里不一样」可看，弹一个空面板只会占掉一行高度。
 */
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { FindingDiff, FindingLine } from './run-display'
import type { FindingOut } from './api'

/** 造一条最小发现项；默认两个值都有、带页码，用例只改它关心的字段 */
function finding(over: Partial<FindingOut> = {}): FindingOut {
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

describe('FindingDiff：两栏对照', () => {
  it('两侧值相同时两栏都写「（未改动）」，不画红框（改没改是律师唯一要判的事）', () => {
    const { container } = render(<FindingDiff finding={finding({ expected: '一百万元', actual: '一百万元' })} />)

    expect(screen.getAllByText('（未改动）')).toHaveLength(2)
    expect(screen.queryByText('（空）')).toBeNull()
    // 一致时差异段为空 → 红框一个都不该有
    expect(container.querySelectorAll('.dv-diff-hit')).toHaveLength(0)
  })

  it('纯数值差异整颗数字进红框（夹逼会把公共的「2」当公共前缀，框看起来像断了）', () => {
    const { container } = render(<FindingDiff finding={finding({ expected: '26,928.87', actual: '20,000.00' })} />)

    const hits = [...container.querySelectorAll('.dv-diff-hit')].map((el) => el.textContent)
    // 出站基线整颗、客户回传整颗，而不是「6,928.87」这类被切开的半颗
    expect(hits).toEqual(['26,928.87', '20,000.00'])
  })

  it('文本差异只框改动那一截，公共前后缀留在框外', () => {
    const { container } = render(
      <FindingDiff finding={finding({ expected: '借款金额 26,928.87 元', actual: '借款金额 20,000.00 元' })} />,
    )

    const hits = [...container.querySelectorAll('.dv-diff-hit')].map((el) => el.textContent)
    expect(hits).toEqual(['26,928.87', '20,000.00'])
    // 共同的前缀在后缀之外照常渲染（两侧各一份）
    expect(screen.getAllByText(/借款金额/)).toHaveLength(2)
  })

  it('一侧为空（客户删掉了这一项）：那一栏写「（空）」，不是「未改动」', () => {
    render(<FindingDiff finding={finding({ expected: '第一项：给付货款', actual: '' })} />)

    // 客户回传侧整栏空 → 「（空）」；出站基线侧有内容且被框 → 没有「未改动」字样
    expect(screen.getByText('（空）')).toBeTruthy()
    expect(screen.queryByText('（未改动）')).toBeNull()
  })

  it('两侧都没值时整个对照面板不渲染（不弹一个没有内容的空面板）', () => {
    const { container } = render(<FindingDiff finding={finding({ expected: '', actual: '' })} />)
    expect(container.innerHTML).toBe('')
  })

  it('没有页码就不写「第 N 页」，也不编 0（页面级差异不属于任何一页）', () => {
    render(<FindingDiff finding={finding({ page: null })} />)

    expect(screen.queryByText(/第 \d+ 页/)).toBeNull()
    expect(screen.getByTestId('finding-diff')).toBeTruthy()
  })

  it('后端把 expected/actual 给成 null 时按空串处理，不抛错也不写「null」', () => {
    // openapi 声明是 string，但历史记录里存在 null（老数据）；两侧都要兜住
    const first = render(<FindingDiff finding={finding({ expected: null as unknown as string, actual: '120000' })} />)
    expect(screen.queryByText(/null/)).toBeNull()
    expect(screen.getAllByText('（空）').length).toBeGreaterThan(0)
    first.unmount()

    render(<FindingDiff finding={finding({ expected: '100000', actual: null as unknown as string })} />)
    expect(screen.queryByText(/null/)).toBeNull()
    expect(screen.getAllByText('（空）').length).toBeGreaterThan(0)
  })
})

describe('FindingLine：档位徽标', () => {
  it('不认识的 severity 按「无法核对」渲染，不冒成红线（假警报比没警报更贵）', () => {
    render(<FindingLine finding={finding({ severity: 'purple', expected: '', actual: '' })} />)

    expect(screen.getByText('无法核对')).toBeTruthy()
    expect(screen.queryByText('红线')).toBeNull()
  })

  it('yellow 是「疑似」：待确认，不等于红线不得放行', () => {
    render(<FindingLine finding={finding({ severity: 'yellow', expected: '', actual: '' })} />)

    expect(screen.getByText('疑似')).toBeTruthy()
    expect(screen.queryByText('红线')).toBeNull()
  })
})

describe('FindingLine：一行摘要与展开入口', () => {
  it('摘要按「出站基线 → 客户回传」写，缺失的一侧写「（空）」', () => {
    render(<FindingLine finding={finding({ expected: '', actual: '120000' })} />)

    expect(screen.getByText('（空） → 120000')).toBeTruthy()
  })

  it('没有可对照的值就不装成按钮（点了什么也不会发生），只留标题', () => {
    render(<FindingLine finding={finding({ expected: '', actual: '' })} />)

    expect(screen.queryByRole('button')).toBeNull()
    expect(screen.queryByText('看差异')).toBeNull()
    expect(screen.getByText('借款金额被改')).toBeTruthy()
  })

  it('收起态：整行是按钮，对照面板挂在 aria-hidden 里（键盘/读屏摸不到藏着的内容）', () => {
    const onOpen = vi.fn()
    render(<FindingLine finding={finding()} onOpen={onOpen} />)

    const line = screen.getByRole('button')
    expect(line.getAttribute('aria-expanded')).toBe('false')
    expect(line.textContent).toContain('100000 → 120000')
    expect(screen.getByTestId('finding-diff').closest('[aria-hidden]')?.getAttribute('aria-hidden')).toBe('true')

    fireEvent.click(line)
    expect(onOpen).toHaveBeenCalledTimes(1)
  })

  it('展开态：面板放出可访问性树，摘要里不再重复写一遍 A → B', () => {
    render(<FindingLine finding={finding()} onOpen={() => undefined} expanded />)

    expect(screen.getByRole('button').getAttribute('aria-expanded')).toBe('true')
    expect(screen.getByTestId('finding-diff').closest('[aria-hidden]')).toBeNull()
    // 两栏已经把值摆在下面，再写一行「A → B」只是把行拉长
    expect(screen.queryByText('100000 → 120000')).toBeNull()
    expect(screen.getByText('收起')).toBeTruthy()
  })
})
