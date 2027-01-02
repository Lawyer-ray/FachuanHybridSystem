/**
 * 一轮多答下方的**唯一入口**：「生成综合结论」工具条 + 评审卡 + 综合结论卡。
 *
 * ## 一个按钮，评审是它的第一步
 *
 * 不再有独立的「评审」按钮：打分只是综合的一个步骤（业务方口径）。工具条右侧是这次
 * 综合的三个参数——执行 agent / 模型 / 是否先评审（默认勾）。评审卡与综合卡**有就
 * 渲染**，不参与"能不能点"的判断（历史轮次只有其中一张的情况很常见）。
 *
 * 一切都只能由点击触发：一轮评审约 5 万 token，自动跑等于替律师决定花钱
 * （见 `use-review-actions`）。
 *
 * ## 后台任务：显示阶段、可以取消
 *
 * 综合在后台跑（常常几分钟）：按钮上显示当前阶段（排队 / 评审 / 综合 / 核验），旁边给
 * 「取消」。关掉页面不会取消，回来接着显示进度或结论。
 *
 * ## 为什么单独成组件
 *
 * `MultiAnswers` 是流式热路径上的 memo 边界（每个 delta 都会重渲），新增的请求
 * 状态/按钮/卡片一律留在本组件里，那条边界只多一个子节点。评审与合成互不依赖：
 * 刷新页面时若只有历史合成记录（没跑评审），综合结论卡照样要显示出来。
 *
 * 拆分记录：工具条右侧的三项设置（执行 / 模型 / 先评审）在 `SynthesisControls`；
 * 本文件只留主按钮、取消、跑不了的提示与两张卡。
 */

import type { SynthesisJob } from '../../adjudication-types'

import { useReviewActions } from './use-review-actions'
import { CrossCritiquePanel } from './CrossCritiquePanel'
import { ReviewSummaryCard } from './ReviewSummaryCard'
import { SynthesisCard } from './SynthesisCard'
import { SynthesisControls } from './SynthesisControls'

/** 主操作：实心深色，视觉上必须压过右侧那排设置项（它是这一栏唯一花钱的按钮）。 */
const PRIMARY_BUTTON_CLASS =
  'inline-flex flex-none items-center gap-1.5 rounded-card bg-foreground px-2.5 py-1.5 text-small font-medium ' +
  'text-background shadow-sm transition-opacity hover:opacity-90 ' +
  'disabled:cursor-not-allowed disabled:opacity-50'

/** 次要操作（取消）：描边，不与主按钮抢视觉。 */
const SECONDARY_BUTTON_CLASS =
  'inline-flex flex-none items-center rounded-card border border-border bg-background px-2 py-1.5 text-small ' +
  'text-foreground/80 transition-colors hover:bg-secondary disabled:cursor-not-allowed disabled:opacity-50'

/** 后台阶段 → 按钮上的进度文案（阶段取值见后端 `synthesis/pipeline.STAGE_*`）。 */
const STAGE_LABELS: Record<string, string> = {
  review: '评审中…',
  synthesis: '综合中…',
  verify: '核验引用中…',
  saving: '保存中…',
}

function progressLabel(job: SynthesisJob | null, submitting: boolean, cancelling: boolean): string {
  if (cancelling) return '正在取消…'
  if (submitting || !job) return '提交中…'
  if (job.status === 'queued') return '排队中…'
  return STAGE_LABELS[job.stage] ?? '生成中…'
}


function Sparkle() {
  return (
    <svg aria-hidden="true" viewBox="0 0 16 16" className="size-3.5">
      <path
        d="M8 1.5 9.4 6 14 7.4 9.4 8.8 8 13.3 6.6 8.8 2 7.4 6.6 6 8 1.5Z"
        fill="currentColor"
        opacity="0.9"
      />
    </svg>
  )
}

export function ReviewPanel({
  target,
  agents,
}: {
  /**
   * 这一轮的评审数据源（`null` = 不挂面板）。
   *
   * `turn` 必须由调用方按「后端口径 + 窗口完整」算出来（见 domain/fusion 的
   * `reviewTurnOf`）：算不出正确轮次时宁可整块不渲染，也不要把别轮的评审挂到
   * 这一轮的答案下面。
   */
  target: { sessionId: string; turn: number } | null
  /** 本轮的栏（`agent_kind`，顺序 = 请求顺序）；调用方必须传稳定引用 */
  agents: readonly string[]
}) {
  const actions = useReviewActions(target?.sessionId ?? null, target?.turn ?? null, agents)
  if (!target) return null

  // 只有**明确**拿到空清单才禁用：null = 还没取到/取失败，judge_models 允许为空，
  // 由服务端按配置或本轮栏模型解析。
  const modelsMissing = actions.judgeModels !== null && actions.judgeModels.length === 0

  return (
    <div className="mt-2 min-w-0 space-y-2" data-testid="review-panel">
      {/* 前店后厂四段状态轨：生产并答 → 交叉质证 → 评审质控 → 综合核验定稿 */}
      <div className="flex flex-wrap items-center gap-1.5 text-micro text-muted-foreground" data-testid="factory-stage-rail">
        <span className="rounded-tag border border-foreground/30 bg-secondary/60 px-1.5 py-0.5 font-medium text-foreground">
          ① 生产并答（{agents.length} 栏）
        </span>
        <span aria-hidden>→</span>
        <span className="rounded-tag border border-border bg-background px-1.5 py-0.5">
          ② 交叉质证（1 轮讨论）
        </span>
        <span aria-hidden>→</span>
        <span
          className={`rounded-tag border px-1.5 py-0.5 ${
            actions.review ? 'border-foreground/30 bg-secondary/60 font-medium text-foreground' : 'border-border bg-background'
          }`}
        >
          ③ 评审质控（Rubric）
        </span>
        <span aria-hidden>→</span>
        <span
          className={`rounded-tag border px-1.5 py-0.5 ${
            actions.synthesis ? 'border-foreground/30 bg-secondary/60 font-medium text-foreground' : 'border-border bg-background'
          }`}
        >
          ④ 综合与法源核验
        </span>
      </div>

      {/* 受控 1 轮交叉质证（匿名互评：共识 / 异议 / 修正） */}
      <CrossCritiquePanel sessionId={target.sessionId} turn={target.turn} agents={agents} />

      {/* 只有一个入口：「生成综合结论」。评审是它的**第一步**（默认勾选），
          不是需要人先点一次的独立动作——业务方口径：打分只是综合的一个步骤。
          评审卡有就展示（历史轮次 / 综合后回读），没有也不影响点按钮。 */}
      <div
        className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-panel border border-border/60 bg-secondary/40 px-2.5 py-2"
        data-testid="synthesis-start"
      >
        <button
          type="button"
          disabled={actions.synthesisRunning || actions.synthesisBlockedReason !== ''}
          title={actions.synthesisBlockedReason || undefined}
          onClick={actions.startSynthesis}
          className={PRIMARY_BUTTON_CLASS}
          data-testid="synthesis-run"
        >
          <Sparkle />
          {actions.synthesisRunning
            ? progressLabel(actions.synthesisJob, actions.synthesisSubmitting, actions.synthesisCancelling)
            : actions.synthesis
              ? '重新生成'
              : '生成综合结论'}
        </button>

        {/* 取消只对已拿到的后台任务有效（提交请求还没回来时没有任务可取消） */}
        {actions.synthesisRunning && actions.synthesisJob && (
          <button
            type="button"
            disabled={actions.synthesisCancelling}
            onClick={actions.cancelSynthesis}
            className={SECONDARY_BUTTON_CLASS}
            data-testid="synthesis-cancel"
          >
            取消
          </button>
        )}

        <SynthesisControls
          agents={agents}
          kind={actions.synthesisKind}
          onKindChange={actions.setSynthesisKind}
          models={actions.synthesisModels}
          model={actions.synthesisModel}
          onModelChange={actions.setSynthesisModel}
          withReview={actions.synthesisWithReview}
          onWithReviewChange={actions.setSynthesisWithReview}
          // 综合在跑：三项都不能改（本轮已开跑，改了只会与已提交的参数对不上）
          disabled={actions.synthesisRunning}
        />
      </div>

      {actions.synthesisBlockedReason && (
        <p className="text-meta text-status-yellow-fg" data-testid="synthesis-blocked">
          {actions.synthesisBlockedReason}
        </p>
      )}

      {modelsMissing && actions.synthesisWithReview && (
        <p className="text-meta text-status-yellow-fg" data-testid="review-models-missing">
          平台无可用评审模型，本次会跳过评审直接综合
        </p>
      )}

      {actions.review && <ReviewSummaryCard review={actions.review} />}
      {actions.synthesis && <SynthesisCard synthesis={actions.synthesis} />}
    </div>
  )
}
