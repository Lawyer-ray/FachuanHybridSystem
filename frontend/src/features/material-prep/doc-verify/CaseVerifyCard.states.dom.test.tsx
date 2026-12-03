// @vitest-environment jsdom
/**
 * 「回传件核对」历史卡的两种非成功态（jsdom）：拉取失败、翻页在途。
 *
 * 为什么单独一份而不是并进 `CaseVerifyCard.dom.test.tsx`：那份钉的是**数据口径**
 * （哪个 state 参数、offset 怎么递增、合并去重），这份只钉「出错和加载中律师看到什么」。
 * 两件事搅在一起时，改筛选逻辑很容易顺手把错误分支改成静默。
 *
 * 锁两件事：
 * 1. **拉取失败必须在卡内说得出来**，并且筛选器仍在（律师能换一档再试）。
 *    这里刻意不 toast：案件详情页上每张卡都 toast 一次会连弹好几个。
 * 2. **「加载更多」在途时按钮变「加载中…」且 disabled**：否则连点会把同一个
 *    offset 拉两遍（后端按 offset 分页，重复拉只会白跑两次、还可能把同一行
 *    塞进列表两次）。
 *
 * mock 的是 `@/lib/api` 的 `createApiClient`（不 mock `./api`）：与同目录其他测试
 * 同口径，顺带验证 URL 与查询参数没被错误态改动。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const kyMock = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('@/lib/api', () => ({ createApiClient: () => kyMock }))

import { CaseVerifyCard } from './CaseVerifyCard'
import type { VerifyRunOut } from './api'

function jsonOf<T>(data: T) {
  return { json: async () => data }
}

/** 「响应体解析失败」：等价于 ky 在取 .json() 时炸掉（4xx/5xx 走的就是这条） */
function jsonFailed(error: unknown) {
  return { json: () => Promise.reject(error as Error) }
}

/** 永不 resolve：用来把「翻页在途」这个瞬间停住 */
function jsonPending() {
  return { json: () => new Promise<never>(() => undefined) }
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
    findings: [],
    coverage: { pages_total: 10, pages_with_text: 10, pages_no_text: 0 },
    created_at: '2026-11-24T10:00:00+08:00',
    ...over,
  }
}

function renderCard(caseId = 7) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const utils = render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <CaseVerifyCard caseId={caseId} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { ...utils, queryClient }
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('CaseVerifyCard：拉取失败', () => {
  it('用后端文案在卡内报错，筛选器仍在（律师能换一档重试，不是一片空白）', async () => {
    kyMock.get.mockReturnValue(
      jsonFailed(Object.assign(new Error('核对服务暂时不可用'), { name: 'HTTPError', data: { message: '核对服务暂时不可用' } })),
    )
    renderCard()

    expect(await screen.findByText(/核对记录加载失败：核对服务暂时不可用/)).toBeTruthy()
    // 错误不等于「本案没有记录」：卡还得在，档位按钮还得能点
    expect(screen.getByRole('button', { name: '全部' })).toBeTruthy()
    expect(screen.queryByText('本案还没有核对记录')).toBeNull()
  })
})

describe('CaseVerifyCard：翻页在途', () => {
  it('「加载更多」点下后变「加载中…」且 disabled，防重复拉同一个 offset', async () => {
    // 第一页 1 条 / 后端说共 3 条 → 还有下一页
    kyMock.get.mockReturnValueOnce(jsonOf({ total: 3, items: [runOf()] })).mockReturnValue(jsonPending())
    renderCard()

    const more = await screen.findByRole('button', { name: '加载更多' })
    expect((more as HTMLButtonElement).disabled).toBe(false)

    fireEvent.click(more)

    // 在途：文案与可用性都要变。只看文案不够——按钮还能点就会被连点
    const pending = await screen.findByRole('button', { name: '加载中…' })
    expect((pending as HTMLButtonElement).disabled).toBe(true)
  })
})
