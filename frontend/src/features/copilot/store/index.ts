/**
 * Copilot 全局状态：转录、审批卡与流式收发。
 *
 * 流的生命周期归 store（模块级 Zustand）而非组件——收起面板不中断流；
 * 会话列表这类服务端状态走 react-query（SessionSidebar），不进本 store。
 *
 * 本文件只做**装配**：state 形状与语义见 types.ts 的 CopilotState，动作按
 * 关注点分片在同目录：
 * - backends.ts      agent 后端选择（新建会话用 pi / dsh，持久化偏好）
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

import { resetUploadReceipts } from '../outgoing'
import { clearNewAnswerSelection, readStoredSession, storeAgentKind, storeSession } from '../persistence'
import type { CopilotState } from '../types'
import { createAnswersSlice } from './answers'
import { createApprovalSlice } from './approval'
import { createAttachmentSlice } from './attachment'
import { createBackendsSlice } from './backends'
import { createBackgroundSlice } from './background'
import { createContextUsageSlice } from './context-usage'
import { createMentionSlice } from './mentions'
import { createQuestionSlice } from './question'
import { createSessionSlice } from './session'
import { bumpSessionEpoch } from './session-epoch'
import { createTurnSlice, EMPTY_STATS } from './turn'
import { createUiToolSlice } from './ui-tools'

export const useCopilot = create<CopilotState>((set, get) => ({
  // ── state 初值 ──────────────────────────────────────────────────────
  sessionId: readStoredSession(),
  messages: [],
  approvals: [],
  streaming: false,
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
      uploadingAttachments: false,
      sending: false,
      draggingFiles: false,
      // 界面动作的运行态与打断标记：残留会让横幅挂着一个不存在的「AI 正在操作」
      uiToolRuns: {},
      abortedAt: null,
      // 后台清单同样是上一个账号的会话事实
      background: [],
      answerAgents: [],
      // 换账号不得带着上一个账号「某栏跑哪个模型」的配置（清单保留，选择清空）
      answerModels: {},
      // 后端清单是部署级信息（不随账号变），保留；只把当前选择交回默认
      selectedAgentKind: '',
    })
    storeAgentKind('')
    // 「新对话」那对键也得清：sessionId 置 null 后 hydrate 会读它们，不清就是
    // 把上一个账号勾过的 AI / 选的模型送到下一个账号的输入区
    clearNewAnswerSelection()
    resetUploadReceipts()
    storeSession(null)
  },
}))
