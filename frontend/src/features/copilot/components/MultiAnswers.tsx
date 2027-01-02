/**
 * 多答（multi-agent answers）的并排渲染：一轮里 2~MAX_ANSWERS 条 assistant 回答
 * 各占一栏，栏头标 agent 名。单栏不走这里（调用方直接渲染普通气泡，见
 * MessageList 的 groupAnswerRuns 分支）——单栏套一层分栏容器会在视觉上暗示
 * 「本来可以有几栏」，那是引入多答之前没有的体验。
 *
 * 为什么单独一个组件而不是在 MessageList 里开分支：MessageList 已接近软红线
 * （350 行），栏头/分隔/窄屏堆叠各是一段布局，塞进去会把气泡逻辑挤散。
 *
 * 为什么改造而不是新建：旧名字是 `DualAnswers`，但它本来就只是「把 N 条回答
 * 并排」——含 `Dual` 的只有名字和写死的 `sm:grid-cols-2`，两处都随多答一起改；
 * 另起一个 MultiAnswers 只会留下一个没人用的 DualAnswers。
 *
 * 宽度约定：`sm` 以上并排（律师在宽面板里并排对照几份意见），窄屏上下堆叠
 * ——侧边栏面板在笔记本上只有 400px 宽，硬塞四列会把每栏压成一行三个字的薯条。
 *
 * **父子分栏**：子 agent（主 agent 派发的子任务）的栏缩进一级 + 栏头挂「子 agent」
 * 徽标，不做折叠/展开。分栏判据是 `laneKey`（见 domain/dual.laneKeyOfMessage）：
 * 没有父运行的栏拿到的 laneKey 就是它自己的 kind，渲染与引入本功能前逐字一致。
 */

import { memo, useMemo } from 'react'

import { agentLabel, distinctAgentKinds, laneKeyOfMessage, parentRunOfLane } from '../domain'
import type { AgentBackendOption, ChatMessage } from '../types'
import { findBackend, noApprovalWarn } from '../store/backends'
import { LaneFactsBadge } from './LaneFactsBadge'
import { LaneUsageChip } from './LaneUsageChip'
import { NoApprovalBadge } from './NoApprovalBadge'
import { ReviewPanel } from './review/ReviewPanel'

/** 栏头：小而克制的标签，各栏视觉上必须能一眼分清谁是谁（以及用哪个模型答的） */
const LABEL_CLASS =
  'mb-1 inline-flex min-w-0 items-center rounded-ctl border border-border bg-secondary/60 px-1.5 py-0.5 text-meta text-muted-foreground'

/**
 * 栏数 → 宽屏下的列数。**按容器宽度而不是视口宽度**分栏。
 *
 * 为什么从 `sm:` 换成 `@sm:`：`sm:` 量的是**视口**，而这个面板宽度与视口无关——
 * 1600px 的屏幕上把 AI 助手停靠在右侧时，面板只有 ~370px，`sm:grid-cols-4` 照样生效，
 * 四栏各分到 80px，每栏变成一行三个字的薯条（实测截图就是这个样子）。
 * 容器查询量的是面板自己的宽度，窄了就塌成上下堆叠，宽了才并排——
 * 这正是这段注释开头想要的效果，只是当初选错了断点类型。
 *
 * 依赖：**父级容器要带 `@container`**（面板消息区已加，见 `MessageList` 的滚动容器）。
 * Tailwind 只认字面量类名，所以这里枚举而不能拼字符串。
 */
const GRID_BY_COLUMNS: Record<number, string> = {
  2: '@xl:grid-cols-2',
  3: '@2xl:grid-cols-3',
  4: '@3xl:grid-cols-4',
  5: '@4xl:grid-cols-5',
}

/** 一栏的外层：主栏无装饰；**子 agent** 的栏缩进一级 + 左侧竖线，一眼看出层级 */
const COLUMN_CLASS = 'min-w-0'
const SUB_LANE_CLASS = 'min-w-0 border-l-2 border-border/60 pl-3'

/**
 * 栏头徽标：这一栏是**子 agent**（主 agent 派发的子任务）跑的。
 *
 * 父子分栏后同 kind 会出现两栏（主栏 + 子栏），只靠品牌名（都是 `Pi`）分不出来，
 * 所以在栏头把「子 agent」写明。悬停给父运行 id：子任务是独立会话，排障时唯一能
 * 把它与主栏对上的就是这两个 id 里的父运行那一个。
 */
function SubLaneBadge({ parentRunId }: { parentRunId: string }) {
  return (
    <span
      className="inline-flex flex-none items-center rounded-ctl border border-border bg-secondary/60 px-1.5 py-0.5 text-meta text-muted-foreground"
      title={`子 agent：主 agent 派发的子任务（父运行 ${parentRunId}）`}
      data-testid="sub-lane-badge"
    >
      子 agent
    </span>
  )
}

/**
 * 栏头正文：「agent · 模型」。
 *
 * 模型这半截是**核心需求**而不是装饰：律师引入多答就是为了比较效果，只写 agent
 * 名的话，同一个 agent 换两个模型跑两栏会看起来像同一个人说了两遍不同的话。
 *
 * 模型名长（`claude-opus-4-5-20251101`）就把栏头撑垮，所以截断到 110px、
 * 悬停显示全名——按像素而非字符截断是因为字宽差异大（`1` vs `W`）。
 */
export function AgentModelHead({ label, model }: { label: string; model?: string }) {
  if (!model) return <>{label}</>
  return (
    <>
      <span className="truncate">{label}</span>
      <span className="mx-1 flex-none opacity-50" aria-hidden>
        ·
      </span>
      <span className="max-w-[110px] truncate" title={model} data-testid="column-model">
        {model}
      </span>
    </>
  )
}

export const MultiAnswers = memo(function MultiAnswers({
  answers,
  renderAnswer,
  highlightKind,
  backends = [],
  reviewTarget = null,
}: {
  answers: ChatMessage[]
  /** 复用 MessageList 的 Bubble（它带了 Markdown / 平滑放字 / 复制按钮全套） */
  renderAnswer: (message: ChatMessage) => React.ReactNode
  /** 当前默认后端的高亮 kind（栏头加粗）；空串表示不高亮 */
  highlightKind?: string
  /**
   * 后端清单（只为读 `capabilities.approval`）：没有审批闸门的那一栏要在栏头说清。
   * 律师是**看完了回答**才决定采不采用的，栏头是他唯一会回看的位置。
   */
  backends?: AgentBackendOption[]
  /**
   * 这一轮评审/综合结论的数据源（`null` = 不挂面板）。
   *
   * `turn` 必须由调用方按「后端口径 + 窗口完整」算出来（见 domain/fusion 的
   * `reviewTurnOf`）：算不出正确轮次时宁可传 null，也不要把别轮的评审挂到这一轮
   * 的答案下面。按钮/卡片的请求状态全部在 ReviewPanel 内，不占本组件的 memo 边界。
   */
  reviewTarget?: { sessionId: string; turn: number } | null
}) {
  // 评审/合成接口的 `agents` 参数（请求顺序）：按 **kind** 去重，不带父运行——
  // 后端的 agent 清单里没有 `pi|r-1` 这种东西（栏的切分是前端的事）。
  const reviewAgents = useMemo(() => distinctAgentKinds(answers), [answers])
  const grid = GRID_BY_COLUMNS[answers.length] ?? GRID_BY_COLUMNS[5]
  return (
    <div className="min-w-0">
      <div className={`grid gap-2 ${grid}`} data-testid="multi-answers" data-columns={answers.length}>
        {answers.map((answer) => {
          const kind = answer.agentKind ?? ''
          const highlighted = Boolean(highlightKind) && kind === highlightKind
          // 这一栏是子 agent 的吗（`parent_run_id` 非空时才非空串）。没有 laneKey 的
          // 消息这里恒为空串，渲染与引入父子分栏前逐字一致。
          const lane = laneKeyOfMessage(answer)
          const parentRunId = parentRunOfLane(lane)
          return (
            <section
              key={answer.id}
              className={parentRunId ? SUB_LANE_CLASS : COLUMN_CLASS}
              data-testid={`multi-column-${kind || 'pi'}`}
              data-lane={lane}
            >
              <div className="flex min-w-0 items-center gap-1">
                {parentRunId ? <SubLaneBadge parentRunId={parentRunId} /> : null}
                <div
                  className={`${LABEL_CLASS} ${highlighted ? 'border-foreground/30 font-medium text-foreground' : ''}`}
                  data-default={highlighted ? 'true' : undefined}
                >
                  <AgentModelHead label={answer.laneLabel || agentLabel(kind)} model={answer.model} />
                </div>
                {answer.kbNames?.map((kbName) => (
                  <span
                    key={kbName}
                    className="mb-1 inline-flex max-w-[120px] flex-none items-center truncate rounded-tag border border-border/80 bg-background px-1.5 py-0.5 text-micro text-muted-foreground"
                    title={`本栏绑定知识库：${kbName}`}
                    data-testid="column-kb-badge"
                  >
                    {kbName}
                  </span>
                ))}
                {/* 这一栏没有人工审批闸门：高危工具不会弹卡（dsh 直接拒绝 / openai-agents 照常执行） */}
                {noApprovalWarn(findBackend(backends, kind)) && <NoApprovalBadge />}
                {/* 体检事实：读这条回答自己的引用/工具/截断标记，零数据时不渲染；
                    放在用量之前——用量文字长，把「没引/没查」挤到栏宽外就白做了 */}
                <LaneFactsBadge message={answer} />
                {/* 分栏用量：多答就是为了比较，栏头必须能看出谁贵谁快 */}
                {/* usage：历史轮次的落库用量；缺省时 chip 自己回落到本轮内存账 */}
                <LaneUsageChip kind={kind} usage={answer.laneUsage} />
              </div>
              {renderAnswer(answer)}
            </section>
          )
        })}
      </div>
      {/* 评审/综合结论面板挂在栏下方：读完答案再裁决（headline 是导航，放前面会先入为主）。
          不自动跑评审（一轮三栏约 5 万 token）：面板里只有按钮，点了才发请求。 */}
      <ReviewPanel target={reviewTarget} agents={reviewAgents} />
    </div>
  )
})
