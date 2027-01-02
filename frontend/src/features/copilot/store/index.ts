/**
 * Copilot 全局状态：转录、审批卡与流式收发。
 *
 * 流的生命周期归 store（模块级 Zustand）而非组件——收起面板不中断流；
 * 会话列表这类服务端状态走 react-query（SessionSidebar），不进本 store。
 *
 * 本文件只做**装配**：state 形状与语义见 types.ts 的 CopilotState，动作按
 * 关注点分片在同目录：
 * - backends.ts      agent 后端选择（新建会话用 pi / dsh，持久化偏好）
 * - bot.ts           收件人（Bot）选择：新建会话交给谁（`bot_id`）
 * - answers.ts       本轮跑哪几个 agent（多答：1~4 栏，逐轮可选）
 * - session.ts       会话生命周期（进入业务范围/切换/历史回放与分页）
 * - turn.ts          一轮对话（发送、流生命周期、插话、后台任务；send 的各阶段在 turn-send.ts）
 * - approval.ts      审批卡（加载合并/决策/失效清理）
 * - background.ts    后台清单（「还有几个在跑」的只读视图：断线续跑/子任务/任务式会话）
 * - attachment.ts    待发草稿（附件/文件夹引用/框选引用 chips，无网络）
 * - context-usage.ts 上下文水位与消息反馈
 * - ui-tools.ts      界面动作（AI 操作页面）的执行态 / 幂等 / 打断
 * - session-epoch.ts 会话纪元守卫（跨 slice 共享的模块级计数器）
 * 领域细节在域根目录：streaming.ts（帧消费）、turn-handlers.ts（轮处理器）、
 * outgoing.ts（附件出站）、transitions.ts（视图过渡）、persistence.ts（会话
 * 持久化）、launch.ts（跨域启动入口）。
 */

import { create } from 'zustand'
import type { StoreApi } from 'zustand'

import { activeLaneKeys } from '../domain/dual'
import { resetUploadReceipts } from '../outgoing'
import {
  clearAllDrafts,
  clearNewAnswerSelection,
  readStoredSession,
  storeAgentKind,
  storeSession,
} from '../persistence'
import type { CopilotState } from '../types'
import { createAnswersSlice } from './answers'
import { createApprovalSlice } from './approval'
import { createAttachmentSlice } from './attachment'
import { createBackendsSlice } from './backends'
import { createBackgroundSlice } from './background'
import { createBotSlice } from './bot'
import { createContextUsageSlice } from './context-usage'
import { createMentionSlice } from './mentions'
import { createQuestionSlice } from './question'
import { createSessionSlice } from './session'
import { bumpSessionEpoch } from './session-epoch'
import type { GetState, SetState, StatePatch } from './slice'
import { createTurnSlice, EMPTY_STATS } from './turn'
import { createUiToolSlice } from './ui-tools'

/**
 * 写 `streaming` 的那一刻同步算出它的派生态 `activeRuns`（字段语义见 state-types.ts）。
 *
 * 为什么在 set 收口做，而不是到调用点逐个手写：写 `streaming` 的地方分散在
 * `store/turn.ts`（regenerate 开流与收尾）与 `store/turn-send.ts`（开流时的
 * beginAnswerTurn、收尾时的 runAnswerStream finally）——收口一处覆盖**每一处**，
 * 不会几处各写一份慢慢漂移（也不必为这一条去改不在本片白名单里的文件）。
 *
 * 只在 `streaming` **取值变化**时重算：既有代码大量用
 * `set((s) => (cond ? {...} : s))` 表达「无变化就不写」，返回同一个 state 对象时
 * zustand 靠引用相等跳过通知；每个 delta 都重算会把这个优化弄没（热路径上白白
 * 多一轮渲染）。取值没变时一致性由上一层保证（`false` 时 activeRuns 必为空）。
 */
function withActiveRuns(patch: StatePatch<CopilotState>, prev: CopilotState): StatePatch<CopilotState> {
  if (patch.streaming === undefined || patch.streaming === prev.streaming) return patch
  const messages = patch.messages ?? prev.messages
  return { ...patch, activeRuns: patch.streaming ? activeLaneKeys(messages) : [] }
}

/**
 * 所有 slice 拿到的 `set`：先把补丁交给 {@link withActiveRuns} 再落到 zustand。
 *
 * 传函数给 rawSet 而不是对象：`(state) => ...` 拿到的是**最新** state，并发补丁
 * 不会用旧快照算 `activeRuns`（与各 slice 里 `set((s) => ...)` 同一口径）。
 */
function wrapSet(rawSet: StoreApi<CopilotState>['setState']): SetState<CopilotState> {
  return (patch) => {
    rawSet((state) => withActiveRuns(typeof patch === 'function' ? patch(state) : patch, state))
  }
}

/** state 初值 + 各 slice 的装配（`set` 已带 `activeRuns` 同步，见 withActiveRuns） */
const createInitialState = (set: SetState<CopilotState>, get: GetState<CopilotState>): CopilotState => ({
  // ── state 初值 ──────────────────────────────────────────────────────
  sessionId: readStoredSession(),
  messages: [],
  approvals: [],
  streaming: false,
  // 派生态（= 仍在流的栏）：与 `streaming` 在同一个 patch 里维护，见 withActiveRuns
  activeRuns: [],
  loadingHistory: false,
  historyLoadError: false,
  // pendingQuestions / questionDrafts 由 createQuestionSlice 提供初值（同 approvals 的模式）
  lastError: null,
  turnStats: EMPTY_STATS,
  turnStatsByLane: {},
  contextUsage: { used: null, total: null },
  compacting: false,
  queuePosition: null,
  queuedSteers: [],
  steering: false,
  context: null,
  pendingFiles: [],
  pendingRefs: [],
  pendingQuote: null,
  pageHint: null,
  lastPageHintSent: null,
  uploadingAttachments: false,
  sending: false,
  draggingFiles: false,
  noMoreHistory: false,
  loadingOlder: false,

  // ── 页面感知（AppShell 路由兜底写粗粒度值，详情页挂载后写精确值覆盖） ──
  setPageHint: (hint) => {
    if (get().pageHint === hint) return
    set({ pageHint: hint })
  },

  // ── 各关注点分片 ────────────────────────────────────────────────────
  ...createBackendsSlice(set, get),
  ...createBotSlice(set, get),
  ...createAnswersSlice(set, get),
  ...createSessionSlice(set, get),
  ...createTurnSlice(set, get),
  ...createApprovalSlice(set, get),
  ...createBackgroundSlice(set, get),
  ...createQuestionSlice(set, get),
  ...createMentionSlice(set, get),
  ...createAttachmentSlice(set, get),
  ...createContextUsageSlice(set, get),
  ...createUiToolSlice(set, get),

  /** 关闭错误提示（只清展示；错误本身已由调用方处理或无法处理） */
  clearError: () => {
    if (get().lastError !== null) set({ lastError: null })
  },

  // ── 全局清理（登出） ────────────────────────────────────────────────
  reset: () => {
    get().stop()
    bumpSessionEpoch()
    set({
      sessionId: null,
      messages: [],
      approvals: [],
      pendingQuestions: [],
      questionDrafts: {},
      streaming: false,
      loadingHistory: false,
      historyLoadError: false,
      lastError: null,
      turnStats: { ...EMPTY_STATS },
      turnStatsByLane: {},
      contextUsage: { used: null, total: null },
      compacting: false,
      queuePosition: null,
      queuedSteers: [],
      steering: false,
      context: null,
      pendingFiles: [],
      pendingRefs: [],
      pendingQuote: null,
      // @ 引用、页面锚点与翻页下限都是上一个账号的会话事实，跨账号残留会跟着
      // 下一账号首条消息出站，或让历史翻页沿用旧下限
      pendingMentions: [],
      pageHint: null,
      lastPageHintSent: null,
      uploadingAttachments: false,
      sending: false,
      draggingFiles: false,
      noMoreHistory: false,
      loadingOlder: false,
      // 界面动作的运行态与打断标记：残留会让横幅挂着一个不存在的「AI 正在操作」
      uiToolRuns: {},
      abortedAt: null,
      // 后台清单同样是上一个账号的会话事实
      background: [],
      answerAgents: [],
      // 换账号不得带着上一个账号「某栏跑哪个模型 / 什么角色」的配置（清单保留，选择清空）
      answerModels: {},
      answerRoles: {},
      answerScopes: {},
      answerKbIds: {},
      // 后端清单是部署级信息（不随账号变），保留；只把当前选择交回默认
      selectedAgentKind: '',
      // 收件人同理：上一个账号的 Bot 不能带进下一个账号的新会话（那个 id 在新账号
      // 名下不可见，建会话会被后端 404）
      selectedBotId: null,
      roundtableBots: [],
      activeTeamId: null,
      activeTeamReviewerIds: [],
      activeTeamRubricId: '',
    })
    storeAgentKind('')
    // 「新对话」那对键也得清：sessionId 置 null 后 hydrate 会读它们，不清就是
    // 把上一个账号勾过的 AI / 选的模型送到下一个账号的输入区
    clearNewAnswerSelection()
    // 全部会话草稿（copilot:draft:*）同样是上一个账号的案情原文：不清的话，
    // 下一个账号打开 Copilot 输入框就会从 new 键回填出来（同浏览器换账号）
    clearAllDrafts()
    resetUploadReceipts()
    storeSession(null)
  },
})

export const useCopilot = create<CopilotState>((rawSet, get) => createInitialState(wrapSet(rawSet), get))
