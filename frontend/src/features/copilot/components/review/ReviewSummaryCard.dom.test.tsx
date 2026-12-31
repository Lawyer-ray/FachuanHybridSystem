// @vitest-environment jsdom
/**
 * 多答裁决卡（jsdom）：汇总卡 / 分歧两侧 / 证据展开 / 采纳条 / 无数据不渲染。
 *
 * 锁的都是一旦错了"看起来正常但会说错话"的地方：
 * - `score === null` 显示「无有效判定」，绝不能显示 0%；
 * - judge 判不了的条目带原因（超时/解析失败的可信度完全不同）；
 * - 分歧点把两侧 judge 引用的原句并排显示；
 * - 采纳回显把「合并」与「采纳某一栏」分开，且 404 = 没记录而不是错误；
 * - 没有评审数据时整块不渲染（不显示空卡）。
 */

import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiSpies = vi.hoisted(() => ({
  fetchReview: vi.fn(),
  adoptReview: vi.fn(),
  fetchReviewAdoption: vi.fn(),
  fetchReviewOptions: vi.fn(),
  fetchSynthesis: vi.fn(),
  runReview: vi.fn(),
}))
vi.mock('../../api', async () => {
  const actual = await vi.importActual<typeof import('../../api')>('../../api')
  return { ...actual, ...apiSpies }
})
// 综合是后台任务：提交 / 轮询 / 取消 / 刷新恢复四个入口在 review-api 里
const jobSpies = vi.hoisted(() => ({
  startSynthesisJob: vi.fn(),
  fetchLatestSynthesisJob: vi.fn(),
  cancelSynthesisJob: vi.fn(),
  waitForSynthesisJob: vi.fn(),
}))
vi.mock('../../review-api', async () => {
  const actual = await vi.importActual<typeof import('../../review-api')>('../../review-api')
  return { ...actual, ...jobSpies }
})

import type { CriteriaVerdict, LaneReview, Review } from '../../adjudication-types'
import { toReviewView, type ReviewAdoptionWire } from '../../domain'
import type { ChatMessage } from '../../types'
import { COPILOT_PREFILL_EVENT } from '../../launch'
import { useCopilot } from '../../store'
import { MultiAnswers } from '../MultiAnswers'
import { ReviewSummaryCard } from './ReviewSummaryCard'
import { agentLabel } from '../../domain/dual'

const lane = (over: Partial<LaneReview> = {}): LaneReview => ({
  lane: 'pi',
  valid: 2,
  yes: 1,
  score: 0.5,
  one_line: '2 条已判，1 条通过',
  ...over,
})

const verdict = (over: Partial<CriteriaVerdict> = {}): CriteriaVerdict => ({
  rubric_id: 'r2',
  lane: 'pi',
  criteria_met: true,
  explanation: '',
  evidence_quote: '',
  judge_model: 'judge-a',
  attempts: 1,
  unscored_reason: '',
  ...over,
})

const reviewWire = (over: Partial<Review> = {}): Review => ({
  review_id: 'rv-1',
  session_id: 's-1',
  turn: 2,
  rubric_id: 'contract-basic',
  rubric_version: 'v1',
  stage: 'shadow',
  lanes: [lane(), lane({ lane: 'dsh', valid: 2, yes: 1, score: 0.5 })],
  verdicts: [verdict()],
  headline: 'pi 栏多数通过；dsh 栏多数通过',
  unverified: [],
  clusters: [],
  clusters_error: '',
  ...over,
})

const adoptionWire = (over: Partial<ReviewAdoptionWire> = {}): ReviewAdoptionWire => ({
  review_id: 'rv-1',
  lane: 'pi',
  merged: false,
  note: '',
  adopted_at: '2026-11-21T00:30:00Z',
  ...over,
})

beforeEach(() => {
  vi.clearAllMocks()
  apiSpies.fetchReviewAdoption.mockResolvedValue({ adoption: null })
  apiSpies.fetchReviewOptions.mockResolvedValue({
    rubric_ids: ['contract_answer_v1'],
    judge_models: ['judge-a'],
    max_lanes: 4,
  })
  // 404 = 该轮还没跑过综合结论 / 没提交过任务（正常态）
  apiSpies.fetchSynthesis.mockRejectedValue(new Error('404'))
  jobSpies.fetchLatestSynthesisJob.mockRejectedValue(new Error('404'))
  jobSpies.startSynthesisJob.mockImplementation(async () => jobWire())
  jobSpies.waitForSynthesisJob.mockImplementation(async (_sessionId: string, job: ReturnType<typeof jobWire>) => ({
    ...job,
    status: 'succeeded',
    synthesis: synthesisWire(),
  }))
})

describe('ReviewSummaryCard：汇总与证据', () => {
  it('默认折叠：<details> 不带 open；但折叠态仍给每栏分数徽标', () => {
    render(<ReviewSummaryCard review={toReviewView(reviewWire())} />)
    const card = screen.getByTestId('review-summary') as HTMLDetailsElement
    expect(card.tagName).toBe('DETAILS')
    // 展开一次 = 四栏打分 + 共识/分歧 + 逐条分歧原文，常常占掉一整屏 → 默认收起
    expect(card.open).toBe(false)
    // "哪栏被扣分了"要一眼可见，不用展开
    expect(screen.getByTestId('review-badge-pi').textContent).toContain('%')
    // 细节仍在 DOM 里（<details> 只是隐藏），按需展开即可
    expect(screen.getByTestId('lane-score-pi')).toBeTruthy()
  })

  it('headline + 每栏 one_line；score=null 显示无有效判定（不是 0%）', () => {
    render(
      <ReviewSummaryCard
        review={toReviewView(
          reviewWire({
            lanes: [lane(), lane({ lane: 'dsh', valid: 0, yes: 0, score: null, one_line: '无有效判定（3 条判不了）' })],
          }),
        )}
      />,
    )
    expect(screen.getByTestId('review-headline').textContent).toBe('pi 栏多数通过；dsh 栏多数通过')
    expect(screen.getByText('2 条已判，1 条通过')).toBeTruthy()
    expect(screen.getByTestId('lane-score-pi').textContent).toBe('50%')
    expect(screen.getByTestId('lane-score-dsh').textContent).toBe('无有效判定')
    expect(screen.queryByText('0%')).toBeNull()
  })

  it('点分数展开 rubric 条目 + judge 引用的原文片段', () => {
    render(
      <ReviewSummaryCard
        review={toReviewView(
          reviewWire({
            verdicts: [
              verdict({ rubric_id: 'r2', explanation: '条款已约定分期', evidence_quote: '甲方应于 6 个月内付款' }),
            ],
          }),
        )}
      />,
    )
    // 展开前不渲染证据
    expect(screen.queryByTestId('evidence-item')).toBeNull()
    fireEvent.click(screen.getByTestId('lane-score-pi'))
    expect(screen.getByTestId('evidence-item')).toBeTruthy()
    expect(screen.getByText('r2')).toBeTruthy()
    expect(screen.getByText(/条款已约定分期/)).toBeTruthy()
    expect(screen.getByTestId('evidence-quote').textContent).toContain('甲方应于 6 个月内付款')
  })

  it('judge 判不了的条目显示原因（判不了 ≠ 不通过）', () => {
    render(
      <ReviewSummaryCard
        review={toReviewView(
          reviewWire({ verdicts: [verdict({ criteria_met: null, unscored_reason: 'timeout' })] }),
        )}
      />,
    )
    fireEvent.click(screen.getByTestId('lane-score-pi'))
    expect(screen.getByText('判不了 · judge 超时')).toBeTruthy()
    expect(screen.queryByText('不通过')).toBeNull()
  })

  it('分歧点并排显示两侧原句', () => {
    render(
      <ReviewSummaryCard
        review={toReviewView(
          reviewWire({
            verdicts: [
              verdict({ rubric_id: 'r7', lane: 'pi', criteria_met: true, evidence_quote: '甲方应于 6 个月内付款' }),
              verdict({ rubric_id: 'r7', lane: 'dsh', criteria_met: false, evidence_quote: '未见付款期限约定' }),
            ],
          }),
        )}
      />,
    )
    const conflicts = screen.getByTestId('review-conflicts')
    expect(conflicts.textContent).toContain('甲方应于 6 个月内付款')
    expect(conflicts.textContent).toContain('未见付款期限约定')
    expect(screen.getByTestId('conflict-r7')).toBeTruthy()
  })

  it('没有分歧时不渲染分歧区', () => {
    render(<ReviewSummaryCard review={toReviewView(reviewWire())} />)
    expect(screen.queryByTestId('review-conflicts')).toBeNull()
  })
})

describe('ReviewSummaryCard：共识 / 分歧（成团）', () => {
  it('多于一栏的簇 = 共识，单栏 = 单独立场；非 tie 时突出代表', () => {
    render(
      <ReviewSummaryCard
        review={toReviewView(
          reviewWire({
            clusters: [
              { member_ids: ['pi', 'dsh'], representative_id: 'pi', tie: false },
              { member_ids: ['openai-agents'], representative_id: 'openai-agents', tie: false },
            ],
          }),
        )}
      />,
    )
    const list = screen.getByTestId('review-clusters')
    expect(list.textContent).toContain('共识：Pi、DeepSeek Harness')
    expect(list.textContent).toContain(`单独立场：${agentLabel('openai-agents')}`)
    expect(screen.getByTestId('cluster-0').getAttribute('data-emphasized')).toBe('true')
    expect(screen.getByTestId('cluster-0').textContent).toContain('代表 Pi')
  })

  it('clustersError 非空：显示「未成团：原因」，绝不显示成「三份全异」', () => {
    render(<ReviewSummaryCard review={toReviewView(reviewWire({ clusters_error: '判等超时' }))} />)
    expect(screen.getByTestId('clusters-error').textContent).toBe('未成团：判等超时')
    expect(screen.queryByTestId('cluster-0')).toBeNull()
    // 失败不是一个结论：既不能说「三份全异」，也不能冒出任何立场组
    expect(screen.getByTestId('review-clusters').textContent).not.toContain('全异')
    expect(screen.getByTestId('review-clusters').textContent).not.toContain('共识：')
    expect(screen.getByTestId('review-clusters').textContent).not.toContain('单独立场')
  })

  it('tie=true：所有簇都不加高亮，也不提示代表', () => {
    render(
      <ReviewSummaryCard
        review={toReviewView(
          reviewWire({
            clusters: [
              { member_ids: ['pi'], representative_id: 'pi', tie: true },
              { member_ids: ['dsh'], representative_id: 'dsh', tie: true },
            ],
          }),
        )}
      />,
    )
    expect(screen.queryAllByTestId(/^cluster-\d+$/).every((item) => item.getAttribute('data-emphasized') === null)).toBe(true)
    expect(screen.getByTestId('clusters-tie').textContent).toContain('没有可判定的代表')
    expect(screen.getByTestId('review-clusters').textContent).not.toContain('代表 Pi')
  })

  it('没有成团结果（空簇且无错误）= 没跑成团：整块不渲染', () => {
    render(<ReviewSummaryCard review={toReviewView(reviewWire())} />)
    expect(screen.queryByTestId('review-clusters')).toBeNull()
    expect(screen.queryByTestId('clusters-error')).toBeNull()
  })
})

describe('AdoptBar：采纳 / 合并 / 回显', () => {
  it('采纳某一栏：POST 带 lane/merged/note，成功后本地回显（不重取评审）', async () => {
    apiSpies.adoptReview.mockResolvedValue(adoptionWire({ lane: 'pi', merged: false, note: '最贴题' }))
    render(<ReviewSummaryCard review={toReviewView(reviewWire())} />)

    fireEvent.change(screen.getByLabelText('采纳理由'), { target: { value: '最贴题' } })
    fireEvent.click(screen.getByRole('button', { name: '采纳 Pi' }))

    await waitFor(() =>
      expect(apiSpies.adoptReview).toHaveBeenCalledWith('rv-1', { lane: 'pi', merged: false, note: '最贴题' }),
    )
    expect((await screen.findByTestId('adopt-state')).textContent).toContain('已采纳 Pi')
    // 判定快照不因采纳而变：不整页重取 review
    expect(apiSpies.fetchReview).not.toHaveBeenCalled()
  })

  it('标为合并：POST lane=null + merged=true，回显「已标为合并采纳」而不是空栏', async () => {
    apiSpies.adoptReview.mockResolvedValue(adoptionWire({ lane: null, merged: true, note: '先合并两版' }))
    render(<ReviewSummaryCard review={toReviewView(reviewWire())} />)

    fireEvent.change(screen.getByLabelText('采纳理由'), { target: { value: '先合并两版' } })
    fireEvent.click(screen.getByRole('button', { name: '标为合并' }))

    await waitFor(() =>
      expect(apiSpies.adoptReview).toHaveBeenCalledWith('rv-1', { lane: null, merged: true, note: '先合并两版' }),
    )
    const state = (await screen.findByTestId('adopt-state')).textContent ?? ''
    expect(state).toContain('已标为合并采纳')
    expect(state).toContain('理由：先合并两版')
    expect(state).not.toContain('null')
  })

  it('挂载时 GET adoption 回显已有采纳（刷新可回放）', async () => {
    apiSpies.fetchReviewAdoption.mockResolvedValue({ adoption: adoptionWire({ lane: null, merged: true, note: '两版一致' }) })
    render(<ReviewSummaryCard review={toReviewView(reviewWire())} />)
    const state = await screen.findByTestId('adopt-state')
    expect(state.textContent).toContain('已标为合并采纳')
    expect(state.textContent).toContain('理由：两版一致')
  })

  it('GET adoption 404 = 还没有记录：静默、不弹错、不阻塞渲染', async () => {
    apiSpies.fetchReviewAdoption.mockRejectedValue(new Error('404'))
    render(<ReviewSummaryCard review={toReviewView(reviewWire())} />)
    await waitFor(() => expect(apiSpies.fetchReviewAdoption).toHaveBeenCalledWith('rv-1'))
    expect(screen.queryByRole('alert')).toBeNull()
    expect(screen.queryByTestId('adopt-state')).toBeNull()
    expect(screen.getByTestId('review-summary')).toBeTruthy()
  })

  it('POST 失败时给出人话错误，且不伪造采纳态', async () => {
    apiSpies.adoptReview.mockRejectedValue(new Error('网络抖动'))
    render(<ReviewSummaryCard review={toReviewView(reviewWire())} />)
    fireEvent.click(screen.getByRole('button', { name: '采纳 Pi' }))
    expect((await screen.findByRole('alert')).textContent).toContain('网络抖动')
    expect(screen.queryByTestId('adopt-state')).toBeNull()
  })
})


/** 综合任务的 wire 形状（刚提交：排队中）。 */
function jobWire(over: Record<string, unknown> = {}) {
  return {
    job_id: 'job-1',
    session_id: 's-1',
    turn: 2,
    status: 'queued',
    stage: '',
    error: '',
    cancel_requested: false,
    review: true,
    created: true,
    created_at: '2026-11-22T00:00:00Z',
    updated_at: '2026-11-22T00:00:00Z',
    synthesis: null,
    ...over,
  }
}

/** 综合结论的 wire 形状（`toSynthesisView` 只读这几个字段）。 */
function synthesisWire() {
  return {
    synthesis_id: 'syn-1',
    session_id: 's-1',
    turn: 2,
    text: '综合稿[来源：pi]',
    model: 'kimi-2.6',
    lanes_used: ['pi', 'dsh'],
    dropped: [],
    citations: [],
    unverified: [],
    tokens: {},
  }
}

describe('MultiAnswers：无评审数据整块不渲染', () => {
  const answers: ChatMessage[] = [
    { id: 'a1', role: 'assistant', content: '主答', agentKind: 'pi' },
    { id: 'a2', role: 'assistant', content: '次答', agentKind: 'dsh' },
  ]

  it('该轮没有评审（404）→ 不渲染空卡；只给「生成综合结论」按钮且不自动跑', async () => {
    apiSpies.fetchReview.mockRejectedValue(new Error('404'))
    render(
      <MultiAnswers
        answers={answers}
        renderAnswer={() => <div />}
        reviewTarget={{ sessionId: 's-1', turn: 2 }}
      />,
    )
    await waitFor(() => expect(apiSpies.fetchReview).toHaveBeenCalledWith('s-1', 2))
    expect(screen.queryByTestId('review-summary')).toBeNull()
    // 只有一个入口：评审并进了综合按钮（打分是其中一步，不再需要先点一次）
    expect(screen.queryByRole('button', { name: '评审' })).toBeNull()
    expect(await screen.findByRole('button', { name: '生成综合结论' })).toBeTruthy()
    // 花了才跑：还没点，绝不能已经发过 POST
    expect(apiSpies.runReview).not.toHaveBeenCalled()
    expect(jobSpies.startSynthesisJob).not.toHaveBeenCalled()
  })

  it('点「生成综合结论」：默认带 review=true（先评审后综合），不为评审单独发请求', async () => {
    apiSpies.fetchReview.mockRejectedValue(new Error('404'))
    // 显式给平台清单：默认模型取自它，不写死就等于依赖别的用例留下的 mock
    apiSpies.fetchReviewOptions.mockResolvedValue({ rubric_ids: [], judge_models: ['judge-a'], max_lanes: 5 })
    render(
      <MultiAnswers
        answers={answers}
        renderAnswer={() => <div />}
        reviewTarget={{ sessionId: 's-1', turn: 2 }}
      />,
    )
    // 等默认模型落到下拉框再点：UI 在平台清单到达前就渲染了按钮
    await waitFor(() => expect((screen.getByTestId('synthesis-model') as HTMLSelectElement).value).toBe('judge-a'))
    fireEvent.click(screen.getByRole('button', { name: '生成综合结论' }))
    await waitFor(() =>
      expect(jobSpies.startSynthesisJob).toHaveBeenCalledWith('s-1', {
        turn: 2,
        agents: ['pi', 'dsh'],
        // 默认选中平台第一个模型（不再留"自动"）
        model: 'judge-a',
        kind: 'pi',
        review: true,
      }),
    )
    // 评审不再单独 POST：它由后端在综合请求里一并跑
    expect(apiSpies.runReview).not.toHaveBeenCalled()
  })

  it('取消勾选「先评审」→ review=false', async () => {
    apiSpies.fetchReview.mockRejectedValue(new Error('404'))
    render(
      <MultiAnswers
        answers={answers}
        renderAnswer={() => <div />}
        reviewTarget={{ sessionId: 's-1', turn: 2 }}
      />,
    )
    const checkbox = (await screen.findByTestId('synthesis-with-review')) as HTMLInputElement
    expect(checkbox.checked).toBe(true)
    fireEvent.click(checkbox)
    fireEvent.click(screen.getByRole('button', { name: '生成综合结论' }))
    await waitFor(() =>
      expect(jobSpies.startSynthesisJob).toHaveBeenCalledWith('s-1', expect.objectContaining({ review: false })),
    )
  })

  it('平台没有可用评审模型 → 评审提示「跳过评审」仍然显示，按钮按缺失原因禁用', async () => {
    apiSpies.fetchReview.mockRejectedValue(new Error('404'))
    apiSpies.fetchReviewOptions.mockResolvedValue({ rubric_ids: [], judge_models: [], max_lanes: 5 })
    render(
      <MultiAnswers
        answers={answers}
        renderAnswer={() => <div />}
        reviewTarget={{ sessionId: 's-1', turn: 2 }}
      />,
    )
    const button = (await screen.findByRole('button', { name: '生成综合结论' })) as HTMLButtonElement
    // 作业化之后：没有可用模型 = 提交出去也会失败，所以按钮禁用并给出原因；
    // 评审那一路仍要说明「跳过评审」（评审是可选增强，缺模型不该连综合一起停掉）。
    expect((await screen.findByTestId('review-models-missing')).textContent).toContain('跳过评审')
    await waitFor(() => expect(button.disabled).toBe(true))
    expect(screen.getByTestId('synthesis-blocked').textContent).toContain('没有')
  })

  it('模型下拉默认选中平台第一个模型，不停在「自动」', async () => {
    apiSpies.fetchReview.mockRejectedValue(new Error('404'))
    apiSpies.fetchReviewOptions.mockResolvedValue({ rubric_ids: [], judge_models: ['kimi-2.6', 'glm53'], max_lanes: 5 })
    render(
      <MultiAnswers
        answers={answers}
        renderAnswer={() => <div />}
        reviewTarget={{ sessionId: 's-1', turn: 2 }}
      />,
    )
    const select = (await screen.findByTestId('synthesis-model')) as HTMLSelectElement
    await waitFor(() => expect(select.value).toBe('kimi-2.6'))
  })

  it('律师明确选了「自动」→ 提交空串（交给后端解析），不被改回清单第一项', async () => {
    apiSpies.fetchReview.mockRejectedValue(new Error('404'))
    apiSpies.fetchReviewOptions.mockResolvedValue({ rubric_ids: [], judge_models: ['kimi-2.6', 'glm53'], max_lanes: 5 })
    render(
      <MultiAnswers
        answers={answers}
        renderAnswer={() => <div />}
        reviewTarget={{ sessionId: 's-1', turn: 2 }}
      />,
    )
    const select = (await screen.findByTestId('synthesis-model')) as HTMLSelectElement
    await waitFor(() => expect(select.value).toBe('kimi-2.6'))

    fireEvent.change(select, { target: { value: '' } })
    expect(select.value).toBe('')
    fireEvent.click(screen.getByRole('button', { name: '生成综合结论' }))

    // 修复前：`synthesisModel || 第一项` 把「自动」改成了 kimi-2.6
    await waitFor(() =>
      expect(jobSpies.startSynthesisJob).toHaveBeenCalledWith('s-1', expect.objectContaining({ model: '' })),
    )
  })

  it('有评审 → 挂出汇总卡；综合按钮始终在（不再依赖评审先跑完）', async () => {
    apiSpies.fetchReview.mockResolvedValue(reviewWire())
    render(
      <MultiAnswers
        answers={answers}
        renderAnswer={() => <div />}
        reviewTarget={{ sessionId: 's-1', turn: 2 }}
      />,
    )
    expect((await screen.findByTestId('review-summary')).textContent).toContain('pi 栏多数通过')
    expect(screen.getByTestId('multi-answers')).toBeTruthy()
    expect(await screen.findByRole('button', { name: '生成综合结论' })).toBeTruthy()
    expect(jobSpies.startSynthesisJob).not.toHaveBeenCalled()
  })
})

describe('ReviewSummaryCard：打回重写（旧评审无 messageId → composer prefill 降级）', () => {
  /** 捕 COPILOT_PREFILL_EVENT 的假 Composer：读到 text 才算送达（与真实监听同判据） */
  function listenPrefill(): { texts: string[]; off: () => void } {
    const texts: string[] = []
    const handler = (event: Event) => {
      const detail = (event as CustomEvent<{ text?: string }>).detail
      const text = detail?.text
      if (text) texts.push(text)
    }
    window.addEventListener(COPILOT_PREFILL_EVENT, handler)
    return { texts, off: () => window.removeEventListener(COPILOT_PREFILL_EVENT, handler) }
  }

  it('只有该栏有未通过条目才出现按钮；全部通过 / 判不了都不出现', () => {
    const passing = render(
      <ReviewSummaryCard
        review={toReviewView(
          reviewWire({
            verdicts: [
              verdict({ rubric_id: 'r1', lane: 'pi', criteria_met: true }),
              verdict({ rubric_id: 'r2', lane: 'dsh', criteria_met: null, unscored_reason: 'timeout' }),
            ],
          }),
        )}
      />,
    )
    expect(screen.queryByTestId('rework-pi')).toBeNull()
    expect(screen.queryByTestId('rework-dsh')).toBeNull()
    passing.unmount()

    render(
      <ReviewSummaryCard
        review={toReviewView(
          reviewWire({
            verdicts: [
              verdict({ rubric_id: 'r1', lane: 'pi', criteria_met: true }),
              verdict({ rubric_id: 'r2', lane: 'dsh', criteria_met: false, explanation: '未引用法条' }),
            ],
          }),
        )}
      />,
    )
    // 只有 dsh 有未通过条目：pi 栏不能跟着出现按钮
    expect(screen.queryByTestId('rework-pi')).toBeNull()
    expect(screen.getByTestId('rework-dsh')).toBeTruthy()
  })

  it('点按钮：把该栏未通过条目的 [rubric_id] explanation 拼进预填事件，不带别栏内容与判不了条目', async () => {
    const prefill = listenPrefill()
    try {
      render(
        <ReviewSummaryCard
          review={toReviewView(
            reviewWire({
              verdicts: [
                verdict({
                  rubric_id: 'r2',
                  lane: 'dsh',
                  criteria_met: false,
                  explanation: '未引用法条依据',
                  evidence_quote: '内部证据引文不该进重写要求',
                }),
                verdict({ rubric_id: 'r5', lane: 'dsh', criteria_met: false, explanation: '结论前后矛盾' }),
                // 判不了（unscored_reason 非空）= 不算未通过，跳过
                verdict({ rubric_id: 'r9', lane: 'dsh', criteria_met: null, unscored_reason: 'timeout' }),
                // 别栏的未通过条目不能混进来
                verdict({ rubric_id: 'r7', lane: 'pi', criteria_met: false, explanation: 'PI 栏自己的问题' }),
              ],
            }),
          )}
        />,
      )
      fireEvent.click(screen.getByTestId('rework-dsh'))
      await waitFor(() => expect(prefill.texts.length).toBe(1))
      // waitFor 已断言长度 = 1；非空断言只为收窄类型（tsc 下 noUncheckedIndexedAccess 会报 undefined）
      const prompt = prefill.texts[0]!
      expect(prompt.split('\n')[0]).toBe('上轮评审未通过以下要点，请按这些意见重写本栏回答：')
      expect(prompt).toContain('[r2] 未引用法条依据')
      expect(prompt).toContain('[r5] 结论前后矛盾')
      expect(prompt).not.toContain('r9')
      expect(prompt).not.toContain('r7')
      expect(prompt).not.toContain('内部证据引文不该进重写要求')
      expect(prompt).not.toContain('PI 栏自己的问题')
      // 落到了本栏的成功回显；不改 Review 快照：不重取评审
      expect(await screen.findByTestId('rework-done-dsh')).toBeTruthy()
      expect(apiSpies.fetchReview).not.toHaveBeenCalled()
    } finally {
      prefill.off()
    }
  })

  it('输入框没挂载（没人消费预填）→ 给出可见失败提示，不静默吞', async () => {
    render(
      <ReviewSummaryCard
        review={toReviewView(
          reviewWire({
            verdicts: [verdict({ lane: 'dsh', criteria_met: false, explanation: '未引用法条' })],
          }),
        )}
      />,
    )
    fireEvent.click(screen.getByTestId('rework-dsh'))
    expect((await screen.findByTestId('rework-error-dsh')).textContent).toContain('输入框还没准备好')
    expect(screen.getByRole('alert').textContent).toContain('打回重写失败')
    expect(screen.queryByTestId('rework-done-dsh')).toBeNull()
  })
})

describe('ReviewSummaryCard：打回重写（有 messageId → 直调 regenerate 只跑该栏）', () => {
  /** 捕获 store.regenerate 调用；`lastError` 非空模拟 store 内部吞掉的失败 */
  function installStore(regenerate: ReturnType<typeof vi.fn>, lastError: string | null = null) {
    useCopilot.setState({
      sessionId: 's-1',
      streaming: false,
      lastError,
      messages: [{ id: 'db-321', role: 'assistant', content: '旧回答', serverId: 321, agentKind: 'dsh' }],
      regenerate: regenerate as never,
    })
  }

  afterEach(() => {
    // 测试内改过 store 的 sessionId/messages/regenerate，不能漏给下个用例
    useCopilot.setState({ sessionId: null, messages: [], streaming: false, lastError: null })
  })

  const withMessageId = (): Review =>
    reviewWire({
      lanes: [
        lane({ lane: 'pi', valid: 2, yes: 2, score: 1 }),
        lane({ lane: 'dsh', valid: 2, yes: 1, score: 0.5, message_id: 321 }),
      ],
      verdicts: [
        verdict({ rubric_id: 'r2', lane: 'dsh', criteria_met: false, explanation: '未引用法条依据' }),
        verdict({ rubric_id: 'r5', lane: 'dsh', criteria_met: false, explanation: '结论前后矛盾' }),
        verdict({ rubric_id: 'r9', lane: 'dsh', criteria_met: null, unscored_reason: 'timeout' }),
        verdict({ rubric_id: 'r7', lane: 'pi', criteria_met: false, explanation: 'PI 栏自己的问题' }),
      ],
    })

  it('点按钮 → regenerate(from_message_id, regenerate, review_feedback)，不发 prefill 事件', async () => {
    const regenerate = vi.fn().mockResolvedValue(undefined)
    installStore(regenerate)
    const prefillTexts: string[] = []
    const handler = (event: Event) => {
      const text = (event as CustomEvent<{ text?: string }>).detail?.text
      if (text) prefillTexts.push(text)
    }
    window.addEventListener(COPILOT_PREFILL_EVENT, handler)
    try {
      render(<ReviewSummaryCard review={toReviewView(withMessageId())} />)
      fireEvent.click(screen.getByTestId('rework-dsh'))
      await waitFor(() => expect(regenerate).toHaveBeenCalledTimes(1))
      // 只跑该栏：from_message_id 是该栏的 message_id，mode=regenerate
      expect(regenerate).toHaveBeenCalledWith(
        321,
        'regenerate',
        '[r2] 未引用法条依据\n[r5] 结论前后矛盾',
      )
      // 只带该栏未通过条目：别栏与判不了（timeout）都不进 review_feedback
      const feedback = regenerate.mock.calls[0]![2] as string
      expect(feedback).not.toContain('r9')
      expect(feedback).not.toContain('r7')
      expect(feedback).not.toContain('PI 栏自己的问题')
      // 走 regenerate 就不能再往输入框填草稿（两条路只能走一条）
      expect(prefillTexts).toEqual([])
      expect(await screen.findByTestId('rework-done-dsh')).toBeTruthy()
      expect(screen.getByTestId('rework-done-dsh').textContent).toContain('打回重写本栏')
    } finally {
      window.removeEventListener(COPILOT_PREFILL_EVENT, handler)
    }
  })

  it('store.regenerate 内部吞掉失败（lastError）→ 可见失败提示，不报成功', async () => {
    const regenerate = vi.fn().mockImplementation(async () => {
      // 真实 store 在 catch 里写 lastError 而不抛（见 store/turn.ts 的 regenerate）
      useCopilot.setState({ lastError: '重生成中断，请稍后重试' })
    })
    installStore(regenerate)

    render(<ReviewSummaryCard review={toReviewView(withMessageId())} />)
    fireEvent.click(screen.getByTestId('rework-dsh'))

    expect((await screen.findByTestId('rework-error-dsh')).textContent).toContain('重生成中断')
    expect(screen.queryByTestId('rework-done-dsh')).toBeNull()
  })

  it('该栏 message_id 不在当前转录里（翻页/切会话）→ 回落 prefill，不调 regenerate', async () => {
    const regenerate = vi.fn().mockResolvedValue(undefined)
    installStore(regenerate)
    useCopilot.setState({ messages: [] })
    const prefill: string[] = []
    const handler = (event: Event) => {
      const text = (event as CustomEvent<{ text?: string }>).detail?.text
      if (text) prefill.push(text)
    }
    window.addEventListener(COPILOT_PREFILL_EVENT, handler)
    try {
      render(<ReviewSummaryCard review={toReviewView(withMessageId())} />)
      fireEvent.click(screen.getByTestId('rework-dsh'))
      await waitFor(() => expect(prefill.length).toBe(1))
      expect(regenerate).not.toHaveBeenCalled()
      expect(prefill[0]).toContain('[r2] 未引用法条依据')
      expect(await screen.findByTestId('rework-done-dsh')).toBeTruthy()
      expect(screen.getByTestId('rework-done-dsh').textContent).toContain('输入框')
    } finally {
      window.removeEventListener(COPILOT_PREFILL_EVENT, handler)
    }
  })
})
