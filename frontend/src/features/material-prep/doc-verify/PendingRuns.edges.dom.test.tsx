// @vitest-environment jsdom
/**
 * 待裁决清单的**边角口径**（jsdom）：跨案件入口、脏数据兜底、错误反馈、勾选撤销。
 *
 * 与 `PendingRuns.dom.test.tsx` 的分工：那份钉的是主链路（逐条揭示节拍、裁决 action、
 * 批量提交的 run_ids、覆盖度文案）。这份只补几处「一眼看不出、错了也不报错」的地方：
 *
 * 1. **同一个清单有两种取数口径**：给了 caseId 走 `unverified`，没给走 `pending`
 *    （材料准备页的全局入口）。这两条错串了不会抛错——律师会在一堆别人的案子里裁决。
 * 2. **跳过原因是机器码**（`ALREADY_DECIDED` 等），后端加了新码而前端没跟上时
 *    **必须把原码写出来**，不能静默成「跳过 1 条」而说不出为什么。
 * 3. **取消勾选要真的减掉**（`withToggled` 只增不减时，批量条会永远留着一条脏 id，
 *    下一批把它再提交一遍，后端只能一条条跳过）。
 * 4. **加载失败只写在区块内、不 toast**：选中案件时这个查询会自动跑，toast 会在
 *    案件页上连弹（这是裁决失败与加载失败反馈方式刻意不同的原因）。
 * 5. **揭示途中按键的语义**：只有 Esc 是「铺满」，其它键什么都不做——否则随便敲个
 *    字母就把现场节拍跳完。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { toast } from 'sonner'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const kyMock = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn(), post: vi.fn() }))
vi.mock('@/lib/api', () => ({ createApiClient: () => kyMock }))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

import { PendingRuns } from './PendingRuns'
import type { VerifyRunOut } from './api'

function jsonOf<T>(data: T) {
  return { json: async () => data }
}

function jsonFailed(error: unknown) {
  return { json: () => Promise.reject(error as Error) }
}

function finding(over: Partial<VerifyRunOut['findings'][number]> = {}): VerifyRunOut['findings'][number] {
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

function renderPending(caseId?: number) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const utils = render(
    <QueryClientProvider client={queryClient}>
      <PendingRuns caseId={caseId} />
    </QueryClientProvider>,
  )
  return { ...utils, queryClient }
}

/** 揭示途中点一下清单区 = 立刻铺满（现场主持人的快进动作） */
function skipReveal() {
  for (const area of screen.queryAllByTestId('findings-reveal')) fireEvent.click(area)
}

beforeEach(() => {
  vi.clearAllMocks()
  window.localStorage.clear()
  kyMock.get.mockReturnValue(jsonOf([]))
})

describe('PendingRuns：跨案件入口（不传 caseId）', () => {
  it('走 pending 端点（带 limit），标题写「全部待裁决的回传件」', async () => {
    kyMock.get.mockReturnValue(jsonOf([runOf()]))
    renderPending()

    expect(await screen.findByText('全部待裁决的回传件')).toBeTruthy()
    expect(kyMock.get.mock.calls[0]?.[0]).toBe('pending')
    expect((kyMock.get.mock.calls[0]?.[1] as { searchParams: Record<string, unknown> }).searchParams).toEqual({
      limit: 50,
    })
  })

  it('没有待裁决件时写「没有待核对的回传件」（不带「本案」——这是跨案件清单）', async () => {
    renderPending()

    expect(await screen.findByText('没有待核对的回传件')).toBeTruthy()
    expect(screen.queryByText('本案没有待核对的回传件')).toBeNull()
  })
})

describe('PendingRuns：脏数据兜底', () => {
  it('回传件文件名缺失时，复选框文案用「未命名回传件」占位（读屏也分得清勾的是哪件）', async () => {
    kyMock.get.mockReturnValue(jsonOf([runOf({ inbound_file_name: '' })]))
    renderPending(7)

    const box = await screen.findByRole('checkbox', { name: '选择「起诉状」（未命名回传件）' })
    expect((box as HTMLInputElement).checked).toBe(false)
  })

  it('发现项没有页码时照常渲染，点开对照里不写「第 N 页」', async () => {
    kyMock.get.mockReturnValue(jsonOf([runOf({ findings: [finding({ page: null })] })]))
    renderPending(7)

    await screen.findByText('借款金额被改')
    skipReveal()
    fireEvent.click(screen.getByRole('button', { name: /借款金额被改/ }))

    expect(screen.getByTestId('finding-diff')).toBeTruthy()
    expect(screen.queryByText(/第 \d+ 页/)).toBeNull()
  })

  it('点一条差异摊开并排对照，再点收回（同一时刻只开一条）', async () => {
    kyMock.get.mockReturnValue(jsonOf([runOf({ findings: [finding(), finding({ code: 'b', title: '落款日期被改', page: 4 })] })]))
    renderPending(7)

    await screen.findByText('借款金额被改')
    skipReveal()
    const line = screen.getByRole('button', { name: /借款金额被改/ })

    fireEvent.click(line)
    expect(line.getAttribute('aria-expanded')).toBe('true')
    // 每一条都有自己的对照面板（折叠的也挂在 DOM 里、只是 aria-hidden），
    // 所以要看「这一条自己展开的那一份」：data-open=true 就是它
    const panel = line.parentElement?.querySelector('[data-open="true"]') as HTMLElement
    expect(within(panel).getByText('出站基线')).toBeTruthy()
    expect(within(panel).getByText('客户回传')).toBeTruthy()

    fireEvent.click(line)
    expect(line.getAttribute('aria-expanded')).toBe('false')
  })
})

describe('PendingRuns：反馈口径', () => {
  it('清单加载失败写在区块内、不 toast（案件页上每选一案都会弹一次）', async () => {
    kyMock.get.mockReturnValue(jsonFailed(Object.assign(new Error('后端炸了'), { data: { message: '后端炸了' } })))
    renderPending(7)

    expect(await screen.findByText(/待裁决清单加载失败：后端炸了/)).toBeTruthy()
    expect(toast.error).not.toHaveBeenCalled()
  })

  it('批量裁决失败：toast 带后端原因（律师主动点的动作必须有反馈）', async () => {
    kyMock.get.mockReturnValue(jsonOf([runOf(), runOf({ id: 5, doc_type: '授权委托书' })]))
    renderPending(7)

    await screen.findByText('起诉状')
    const boxes = screen.getAllByRole('checkbox')
    fireEvent.click(boxes[0]!)
    kyMock.post.mockReturnValue(jsonFailed(Object.assign(new Error('批量接口 500'), { data: { message: '批量接口 500' } })))

    fireEvent.click(screen.getByRole('button', { name: '批量采纳' }))

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('批量裁决失败：批量接口 500'))
  })

  it('跳过原因是前端不认识的机器码时，把原码写进 toast（不静默成「跳过 1 条」）', async () => {
    kyMock.get.mockReturnValue(jsonOf([runOf(), runOf({ id: 5, doc_type: '授权委托书' })]))
    renderPending(7)

    await screen.findByText('起诉状')
    fireEvent.click(screen.getAllByRole('checkbox')[0]!)
    kyMock.post.mockReturnValue(
      jsonOf({ decided: 0, skipped: 1, items: [{ run_id: 3, skipped_reason: 'SOMETHING_NEW_FROM_BACKEND' }] }),
    )

    fireEvent.click(screen.getByRole('button', { name: '批量采纳' }))

    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        '批量采纳完成：已处理 0 条，跳过 1 条',
        { description: 'SOMETHING_NEW_FROM_BACKEND 1 条' },
      ),
    )
  })
})

describe('PendingRuns：勾选撤销与揭示键盘', () => {
  it('取消勾选后批量条消失（选中集只增不减会留下脏 id 再提交一遍）', async () => {
    kyMock.get.mockReturnValue(jsonOf([runOf()]))
    renderPending(7)

    const box = await screen.findByRole('checkbox')
    fireEvent.click(box)
    expect(screen.getByText('已选 1 条')).toBeTruthy()

    fireEvent.click(box)
    expect(screen.queryByText('已选 1 条')).toBeNull()
    expect(screen.queryByRole('button', { name: '批量采纳' })).toBeNull()
  })

  it('揭示途中敲别的键不铺满，只有 Esc 才是「跳过逐条揭示」', async () => {
    kyMock.get.mockReturnValue(
      jsonOf([
        runOf({
          findings: [
            finding({ code: 'a', title: '缺少第 5 页', page: 5 }),
            finding({ code: 'b', title: '借款金额被改', page: 2 }),
            finding({ code: 'c', title: '缺少签章', page: 8 }),
          ],
        }),
      ]),
    )
    renderPending(7)

    await screen.findByText('缺少第 5 页')
    expect(screen.queryByText('缺少签章')).toBeNull()

    fireEvent.keyDown(window, { key: 'a' })
    expect(screen.queryByText('缺少签章')).toBeNull()

    fireEvent.keyDown(window, { key: 'Escape' })
    expect(screen.getByText('缺少签章')).toBeTruthy()
  })
})

describe('PendingRuns：区块结构', () => {
  it('清单整体有可访问名（读屏与演示脚本按角色定位它）', async () => {
    kyMock.get.mockReturnValue(jsonOf([runOf()]))
    renderPending(7)

    await screen.findByText('起诉状')
    const section = screen.getByRole('region', { name: '待裁决的回传件' })
    expect(within(section).getByRole('checkbox')).toBeTruthy()
  })
})
