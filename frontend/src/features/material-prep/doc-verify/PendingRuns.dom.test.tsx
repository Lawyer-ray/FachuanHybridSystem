// @vitest-environment jsdom
/**
 * 待裁决回传件清单（jsdom）。
 *
 * mock 的是 `@/lib/api` 的 `createApiClient`，**不 mock `./api`**：这样这四个函数
 * 的 URL / 查询参数 / 请求体也一并被验证（`.json()` 之外没有别的活，形状由后端
 * schema 保证）。
 *
 * 锁六件事（每一件错了律师都会做出错误处置）：
 * 1. 三档 severity 都渲染出来且档位可分（红线 / 疑似 / 无法核对）；
 * 2. `pages_no_text > 0` 必须显式写「N 页无文本层，未核对」——否则律师以为整份都比过了；
 * 3. 「采纳改动」真的是 `action=accept`、「退回重签」是 `reject`（两个按钮调反了
 *    等于把客户改错的地方直接放行）；
 * 4. 空白清单说的是「本案没有待核对的回传件」，不是静默不渲染；
 * 5. 批量与「要求重出」各自的口径：批量一次提交这一批 `run_ids` 并把 decided/skipped
 *    都报出来；`reissue` **不**把条从清单里拿掉（后端只把 accept/reject 当已裁决）；
 * 6. 逐条揭示：第一节拍替主持人念完一条前不出第二条；揭示没走完（含「还有 N 条未显示」
 *    没展开）裁决按钮不可点；点一下区域 / Esc / reduced-motion 都能跳过节拍直接铺满。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { toast } from 'sonner'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const kyMock = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn(), post: vi.fn() }))
vi.mock('@/lib/api', () => ({ createApiClient: () => kyMock }))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

import { PendingRuns } from './PendingRuns'
import type { VerifyRunOut } from './api'

/**
 * ky 的 `get/put/post` 返回的是「可 await 且带 .json()」的 ResponsePromise，
 * 而 `./api` 里写的是 `.get(...).json<T>()` —— 所以桩只给 `.json()` 一个能力即可。
 */
function jsonOf<T>(data: T) {
  return { json: async () => data }
}

/**
 * 失败路径：`./api` 拿到 .json() 才拒绝，等价于 ky 在取响应体时炸掉。
 * 断言里用的是 ky 的 HTTPError 形状（`{ name, data: { message } }` 的普通对象，
 * 与仓库里其他接口单测一致），所以这里把 reason 按 Error 传。
 */
function jsonFailed(error: unknown) {
  return { json: () => Promise.reject(error as Error) }
}

function finding(over: Partial<VerifyRunOut['findings'][number]>) {
  return {
    kind: 'field',
    code: 'code',
    title: '标题',
    severity: 'yellow',
    detail: '',
    expected: '',
    actual: '',
    page: null,
    ...over,
  }
}

/** 一件待裁决：三档发现项都齐（外加一条 yellow），覆盖度里有一页无文本层 */
function runOf(over: Partial<VerifyRunOut> = {}): VerifyRunOut {
  return {
    id: 3,
    artifact_id: 9,
    case_id: 7,
    // 跨案件清单靠它定位「是哪一件」，后端一定会给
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
    findings: [
      finding({
        kind: 'field',
        code: 'amount_changed',
        title: '借款金额被改',
        severity: 'red',
        detail: '与基线不一致',
        expected: '100000',
        actual: '120000',
        page: 2,
      }),
      finding({
        kind: 'paragraph',
        code: 'paragraph_missing',
        title: '诉请第二项缺失',
        severity: 'yellow',
        expected: '第二项存在',
        page: 3,
      }),
      finding({
        kind: 'coverage',
        code: 'page_no_text',
        title: '第 5 页无文本层',
        severity: 'gray',
        page: 5,
      }),
      finding({ code: 'date_changed', title: '落款日期被改', severity: 'yellow', page: 4 }),
    ],
    coverage: { pages_total: 10, pages_with_text: 9, pages_no_text: 1, text_compared: true },
    created_at: '2026-11-24T10:00:00+08:00',
    ...over,
  }
}

/** 三条缺陷：不到 `FINDINGS_SHOWN`，揭示完就走得到裁决按钮（逐条节拍的最小用例）。 */
function threeFindings() {
  return [
    finding({ code: 'page_missing', title: '缺少第 5 页', severity: 'red', page: 5 }),
    finding({
      code: 'amount_changed',
      title: '借款金额被改',
      severity: 'red',
      expected: '100000',
      actual: '120000',
      page: 2,
    }),
    finding({ code: 'seal_missing', title: '缺少签章', severity: 'yellow', page: 8 }),
  ]
}

/** 六条缺陷（真机验收时的样子：缺页 / 金额 / 签章 …）：前三条先揭示，三条折起来。 */
function sixFindings() {
  return [
    ...threeFindings(),
    finding({ code: 'date_changed', title: '落款日期被改', severity: 'yellow', page: 4 }),
    finding({ code: 'paragraph_missing', title: '诉请第二项缺失', severity: 'yellow', page: 3 }),
    finding({ code: 'page_no_text', title: '第 9 页无文本层', severity: 'gray', page: 9 }),
  ]
}

/**
 * 「跳过」逐条揭示：点一下清单区（现场主持人快进就是这个动作）。
 * 已经铺满的清单区没有 onClick，这几下是空操作。
 */
function skipReveal() {
  for (const area of screen.queryAllByTestId('findings-reveal')) fireEvent.click(area)
}

/** 铺满 + 展开每一行的「还有 N 条未显示」，直到这一件的全部发现项都在场（= 裁决按钮可点）。 */
function revealEverything() {
  for (let round = 0; round < 3; round += 1) {
    skipReveal()
    const more = screen.queryAllByRole('button', { name: /还有 \d+ 条未显示/ })
    if (more.length === 0) return
    for (const button of more) fireEvent.click(button)
  }
}

/** 裁决按钮当前是否可点（揭示闸门的断言都走它，免得每条用例各写一遍断言）。 */
function decideDisabled(name: '采纳改动' | '退回重签' | '要求重出'): boolean {
  return (screen.getByRole('button', { name }) as HTMLButtonElement).disabled
}

/** 第二件待裁决（不同文书名、不同 id）：批量要按条分清这一批到底是哪几条。 */
function otherRunOf(): VerifyRunOut {
  return runOf({
    id: 5,
    artifact_id: 12,
    doc_type: '授权委托书',
    state: 'unverifiable',
    state_label: '无法核对',
    inbound_file_name: '授权委托书-回传.pdf',
  })
}

function renderPending(caseId = 7) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const utils = render(
    <QueryClientProvider client={queryClient}>
      <PendingRuns caseId={caseId} />
    </QueryClientProvider>,
  )
  return { ...utils, queryClient }
}

beforeEach(() => {
  vi.clearAllMocks()
  // 慢放档存在 localStorage（`fachuan.demo.pace`）：不清会让上一个用例设的 slow 漏下去
  window.localStorage.clear()
  kyMock.get.mockReturnValue(jsonOf([]))
  kyMock.post.mockReturnValue(
    jsonOf({
      id: 11,
      verification_id: 3,
      action: 'accept',
      reason: '',
      decided_by_id: 1,
      decided_at: '2026-11-24T11:00:00+08:00',
    }),
  )
})

describe('PendingRuns：空态', () => {
  it('没有待裁决件时写「本案没有待核对的回传件」', async () => {
    const { container } = renderPending()

    expect(await screen.findByText('本案没有待核对的回传件')).toBeTruthy()
    // 清单按案件拉：case_id 必须带上，否则后端拿不到案
    expect(kyMock.get).toHaveBeenCalledWith(
      'unverified',
      expect.objectContaining({ searchParams: { case_id: 7 } }),
    )
    container.remove()
  })
})

describe('PendingRuns：清单渲染', () => {
  it('文书名 + 状态 + 覆盖率（含「N 页无文本层，未核对」）', async () => {
    kyMock.get.mockReturnValue(jsonOf([runOf()]))
    const { container } = renderPending()

    expect(await screen.findByText('起诉状')).toBeTruthy()
    expect(screen.getByText('检出问题')).toBeTruthy()
    expect(
      screen.getByText('覆盖率 9/10 页 · 1 页无文本层，未核对'),
    ).toBeTruthy()
    container.remove()
  })

  it('三档 severity 各渲染一条：红线 / 疑似 / 无法核对，且带 expected → actual', async () => {
    kyMock.get.mockReturnValue(jsonOf([runOf()]))
    const { container } = renderPending()

    await screen.findByText('起诉状')
    // 缺陷是逐条揭示的（见下面的「逐条揭示」）：先把这一批铺满再看三档
    skipReveal()
    const body = within(document.body)
    expect(body.getByText('红线')).toBeTruthy()
    expect(body.getByText('借款金额被改')).toBeTruthy()
    expect(body.getByText('100000 → 120000')).toBeTruthy()

    expect(body.getByText('疑似')).toBeTruthy()
    expect(body.getByText('诉请第二项缺失')).toBeTruthy()
    // expected 有、actual 空 → 空的一侧写成「（空）」，不留一个没有下文的箭头
    expect(body.getByText('第二项存在 → （空）')).toBeTruthy()

    expect(body.getByText('无法核对')).toBeTruthy()
    expect(body.getByText('第 5 页无文本层')).toBeTruthy()

    // 只摊开前三条：第四条不显示，但要说还剩几条，别让律师以为只有这些
    expect(body.queryByText('落款日期被改')).toBeNull()
    expect(body.getByText('还有 1 条未显示')).toBeTruthy()
    container.remove()
  })
})

describe('PendingRuns：逐条揭示（现场跟着念）', () => {
  it('展开后一条条出现：第一条立刻在场，全部揭示完才放开裁决按钮', async () => {
    kyMock.get.mockReturnValue(jsonOf([runOf({ findings: threeFindings() })]))
    const { container } = renderPending()

    await screen.findByText('起诉状')
    // 第一条立刻在场（否则点开先空白一拍，现场像没反应），第二、三条还在路上
    expect(screen.getByText('缺少第 5 页')).toBeTruthy()
    expect(screen.queryByText('借款金额被改')).toBeNull()
    expect(decideDisabled('采纳改动')).toBe(true)
    // 每条带 120ms 淡入（节拍是 700ms，慢放 ×2 = 1.4s，见下一用例）
    const firstLine = screen.getByTestId('findings-reveal').firstElementChild as HTMLElement
    expect(firstLine.className).toContain('fade-in')
    expect(firstLine.style.animationDuration).toBe('120ms')

    await waitFor(() => expect(screen.getByText('借款金额被改')).toBeTruthy(), { timeout: 1500 })
    await waitFor(() => expect(screen.getByText('缺少签章')).toBeTruthy(), { timeout: 1500 })
    // 揭示完了：按钮放开，"为什么不能点"的提示也跟着撤掉
    await waitFor(() => expect(decideDisabled('采纳改动')).toBe(false))
    expect(screen.getByRole('button', { name: '采纳改动' }).title).toBe('')
    container.remove()
  })

  it('慢放档：节拍×2——900ms 时第二条还没出来', async () => {
    window.localStorage.setItem('fachuan.demo.pace', 'slow')
    kyMock.get.mockReturnValue(jsonOf([runOf({ findings: threeFindings() })]))
    const { container } = renderPending()

    await screen.findByText('起诉状')
    expect(screen.getByText('缺少第 5 页')).toBeTruthy()
    // 正常档 700ms 早该出第二条了；慢放是 1.4s，所以 900ms 还只有一条
    await new Promise((resolve) => setTimeout(resolve, 900))
    expect(screen.queryByText('借款金额被改')).toBeNull()
    await waitFor(() => expect(screen.getByText('借款金额被改')).toBeTruthy(), { timeout: 1500 })
    container.remove()
  })

  it('跳过：点一下清单区铺满首批，剩下一批按 Esc 也立刻铺满', async () => {
    kyMock.get.mockReturnValue(jsonOf([runOf({ findings: sixFindings() })]))
    const { container } = renderPending()

    await screen.findByText('起诉状')
    skipReveal()
    // 前三批一次到位，不等节拍
    expect(screen.getByText('缺少第 5 页')).toBeTruthy()
    expect(screen.getByText('借款金额被改')).toBeTruthy()
    expect(screen.getByText('缺少签章')).toBeTruthy()
    // 还有 3 条没看全 → 裁决按钮仍然不可点
    expect(decideDisabled('采纳改动')).toBe(true)
    expect(decideDisabled('退回重签')).toBe(true)
    expect(decideDisabled('要求重出')).toBe(true)

    fireEvent.click(screen.getByRole('button', { name: '还有 3 条未显示' }))
    // 展开后继续逐条：第四条还没到
    expect(screen.queryByText('落款日期被改')).toBeNull()
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(screen.getByText('落款日期被改')).toBeTruthy()
    expect(screen.getByText('诉请第二项缺失')).toBeTruthy()
    expect(screen.getByText('第 9 页无文本层')).toBeTruthy()
    expect(decideDisabled('采纳改动')).toBe(false)
    container.remove()
  })

  it('没展开「还有 N 条未显示」也算没看完：裁决按钮继续不可点', async () => {
    kyMock.get.mockReturnValue(jsonOf([runOf()]))
    const { container } = renderPending()

    await screen.findByText('起诉状')
    skipReveal()
    expect(screen.getByText('还有 1 条未显示')).toBeTruthy()
    expect(decideDisabled('采纳改动')).toBe(true)
    // 展开并铺满剩下那条才放开
    revealEverything()
    expect(decideDisabled('采纳改动')).toBe(false)
    container.remove()
  })

  it('prefers-reduced-motion: reduce → 直接铺满，不排节拍也不加淡入', async () => {
    Object.defineProperty(window, 'matchMedia', {
      configurable: true,
      writable: true,
      value: vi.fn(() => ({ matches: true })),
    })
    kyMock.get.mockReturnValue(jsonOf([runOf({ findings: sixFindings() })]))
    const { container } = renderPending()

    try {
      await screen.findByText('起诉状')
      // 首批三条同步在场，没有等待
      expect(screen.getByText('缺少第 5 页')).toBeTruthy()
      expect(screen.getByText('借款金额被改')).toBeTruthy()
      expect(screen.getByText('缺少签章')).toBeTruthy()
      // 减少动效不是减信息：折叠的 3 条照旧要点开，只是点开后一步到位
      expect(screen.getByTestId('findings-reveal').firstElementChild?.className).toBeFalsy()
      fireEvent.click(screen.getByRole('button', { name: '还有 3 条未显示' }))
      expect(screen.getByText('落款日期被改')).toBeTruthy()
      expect(screen.getByText('第 9 页无文本层')).toBeTruthy()
      expect(decideDisabled('采纳改动')).toBe(false)
    } finally {
      container.remove()
      // jsdom 本来没有 matchMedia：清掉，别漏给后面的用例
      Reflect.deleteProperty(window, 'matchMedia')
    }
  })
})

describe('PendingRuns：裁决', () => {
  it('点「采纳改动」：POST decision 且 action=accept，成功后 toast 并重拉清单', async () => {
    kyMock.get.mockReturnValue(jsonOf([runOf()]))
    const { container } = renderPending()

    await screen.findByRole('button', { name: '采纳改动' })
    // 揭示没走完时按钮不可点（点了会直接跳屏，动画白演），先铺满
    revealEverything()
    fireEvent.click(screen.getByRole('button', { name: '采纳改动' }))

    await waitFor(() =>
      expect(kyMock.post).toHaveBeenCalledWith(
        'runs/3/decision',
        expect.objectContaining({ json: { action: 'accept', reason: '' } }),
      ),
    )
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('已采纳改动', expect.anything()))
    // 裁决过就不该留在清单里：失效重拉由后端口径决定
    await waitFor(() => expect(kyMock.get).toHaveBeenCalledTimes(2))
    container.remove()
  })

  it('点「退回重签」：action=reject', async () => {
    kyMock.get.mockReturnValue(jsonOf([runOf()]))
    const { container } = renderPending()

    await screen.findByRole('button', { name: '退回重签' })
    revealEverything()
    fireEvent.click(screen.getByRole('button', { name: '退回重签' }))

    await waitFor(() =>
      expect(kyMock.post).toHaveBeenCalledWith(
        'runs/3/decision',
        expect.objectContaining({ json: { action: 'reject', reason: '' } }),
      ),
    )
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('已退回重签', expect.anything()))
    container.remove()
  })

  it('裁决失败：用后端文案 toast，不静默吞掉', async () => {
    kyMock.get.mockReturnValue(jsonOf([runOf()]))
    kyMock.post.mockReturnValue(jsonFailed({ name: 'HTTPError', data: { message: '该件已有裁决' } }))
    const { container } = renderPending()

    await screen.findByRole('button', { name: '采纳改动' })
    revealEverything()
    fireEvent.click(screen.getByRole('button', { name: '采纳改动' }))

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith('裁决失败：该件已有裁决'),
    )
    container.remove()
  })
})

describe('PendingRuns：要求重出', () => {
  it('点「要求重出」：action=reissue，且刷新后这条仍在清单里', async () => {
    // 后端只把 accept/reject 当「已裁决」（DECIDED_ACTIONS），reissue 之后这条仍在
    // 待裁决口径里——所以刷新回来它还在，toast 也不能说「已移除」。
    kyMock.get.mockReturnValueOnce(jsonOf([runOf()])).mockReturnValue(jsonOf([runOf()]))
    const { container } = renderPending()

    await screen.findByRole('button', { name: '要求重出' })
    revealEverything()
    fireEvent.click(screen.getByRole('button', { name: '要求重出' }))

    await waitFor(() =>
      expect(kyMock.post).toHaveBeenCalledWith(
        'runs/3/decision',
        expect.objectContaining({ json: { action: 'reissue', reason: '' } }),
      ),
    )
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        '已要求重出',
        expect.objectContaining({ description: expect.stringContaining('仍在待裁决清单') }),
      ),
    )
    // 失效重拉之后这一条还在：不是本地删行骗自己
    await waitFor(() => expect(kyMock.get).toHaveBeenCalledTimes(2))
    expect(await screen.findByText('起诉状')).toBeTruthy()
    expect(screen.getByRole('button', { name: '要求重出' })).toBeTruthy()
    container.remove()
  })
})

describe('PendingRuns：批量裁决', () => {
  it('勾选 2 条才出现批量条；「批量采纳」一次提交这一批 run_ids 并把跳过数报出来', async () => {
    kyMock.get
      .mockReturnValueOnce(jsonOf([runOf(), otherRunOf()]))
      // 重拉后只剩被跳过的那条（起诉状已裁掉）
      .mockReturnValue(jsonOf([otherRunOf()]))
    kyMock.post.mockReturnValue(
      jsonOf({
        decided: 1,
        skipped: 1,
        items: [
          { run_id: 3, decision_id: 11 },
          { run_id: 5, skipped_reason: 'ALREADY_DECIDED' },
        ],
      }),
    )
    const { container } = renderPending()

    const first = await screen.findByLabelText(/选择「起诉状」/)
    // 一条都没选时不该出现批量条（否则会让人以为默认全选）
    expect(screen.queryByText(/已选/)).toBeNull()

    fireEvent.click(first)
    expect(screen.getByText('已选 1 条')).toBeTruthy()
    fireEvent.click(screen.getByLabelText(/选择「授权委托书」/))
    expect(screen.getByText('已选 2 条')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '批量采纳' }))

    await waitFor(() =>
      expect(kyMock.post).toHaveBeenCalledWith(
        'decisions/batch',
        expect.objectContaining({
          json: { run_ids: [3, 5], action: 'accept', reason: '' },
        }),
      ),
    )
    // toast 必须同时说清「处理了几条、跳过几条、为什么跳过」
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        expect.stringContaining('已处理 1 条，跳过 1 条'),
        expect.objectContaining({ description: expect.stringContaining('已有裁决') }),
      ),
    )
    // 批量完清空选中 + 重拉清单：还没裁掉的那条仍在，且不再被勾着
    await waitFor(() => expect(screen.queryByText(/已选/)).toBeNull())
    await waitFor(() => expect(kyMock.get).toHaveBeenCalledTimes(2))
    expect(await screen.findByText('授权委托书')).toBeTruthy()
    expect((screen.getByLabelText(/选择「授权委托书」/) as HTMLInputElement).checked).toBe(false)
    container.remove()
  })

  it('「批量退回」也是这一批一起走 action=reject', async () => {
    kyMock.get.mockReturnValue(jsonOf([runOf(), otherRunOf()]))
    kyMock.post.mockReturnValue(jsonOf({ decided: 2, skipped: 0, items: [] }))
    const { container } = renderPending()

    fireEvent.click(await screen.findByLabelText(/选择「起诉状」/))
    fireEvent.click(screen.getByLabelText(/选择「授权委托书」/))
    fireEvent.click(screen.getByRole('button', { name: '批量退回' }))

    await waitFor(() =>
      expect(kyMock.post).toHaveBeenCalledWith(
        'decisions/batch',
        expect.objectContaining({
          json: { run_ids: [3, 5], action: 'reject', reason: '' },
        }),
      ),
    )
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        expect.stringContaining('已处理 2 条，跳过 0 条'),
        expect.anything(),
      ),
    )
    container.remove()
  })

  it('数据刷新后，已不在清单里的 id 从选中集自动剔除', async () => {
    kyMock.get
      .mockReturnValueOnce(jsonOf([runOf(), otherRunOf()]))
      // 别处把「起诉状」裁掉了：新清单里只剩授权委托书
      .mockReturnValue(jsonOf([otherRunOf()]))
    const { container, queryClient } = renderPending()

    fireEvent.click(await screen.findByLabelText(/选择「起诉状」/))
    fireEvent.click(screen.getByLabelText(/选择「授权委托书」/))
    expect(screen.getByText('已选 2 条')).toBeTruthy()

    await act(async () => {
      await queryClient.invalidateQueries()
    })

    await waitFor(() => expect(screen.getByText('已选 1 条')).toBeTruthy())
    expect((screen.getByLabelText(/选择「授权委托书」/) as HTMLInputElement).checked).toBe(true)
    container.remove()
  })
})

describe('PendingRuns：覆盖度口径', () => {
  it('没有覆盖度键时不编数字，直接说未知', async () => {
    kyMock.get.mockReturnValue(jsonOf([runOf({ findings: [], coverage: {} })]))
    const { container } = renderPending()

    expect(await screen.findByText('覆盖度：未知')).toBeTruthy()
    container.remove()
  })

  it('全页都有文本层时不写多余的「N 页无文本层」', async () => {
    kyMock.get.mockReturnValue(
      jsonOf([runOf({ findings: [], coverage: { pages_total: 6, pages_with_text: 6, pages_no_text: 0 } })]),
    )
    const { container } = renderPending()

    expect(await screen.findByText('覆盖率 6/6 页')).toBeTruthy()
    container.remove()
  })

  it('后端只给总页数与缺文本页时按差值推算有文本层的页数', async () => {
    kyMock.get.mockReturnValue(
      jsonOf([runOf({ findings: [], coverage: { pages_total: 10, pages_no_text: 2 } })]),
    )
    const { container } = renderPending()

    expect(await screen.findByText('覆盖率 8/10 页 · 2 页无文本层，未核对')).toBeTruthy()
    container.remove()
  })
})
