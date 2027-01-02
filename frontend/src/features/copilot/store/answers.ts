/**
 * store slice：本轮跑哪几个 agent、各用哪个模型（多答＝一轮并排 1~MAX_ANSWERS 栏）。
 *
 * 为什么选择放进 store 而不是组件本地 state：`send` 在 `store/turn.ts` 里开流前
 * 就要知道「本轮有几栏、每栏哪个模型」——建气泡、事件路由、请求体全依赖它，而
 * 这些都发生在用户敲下回车那一刻，不是组件能拦的路由。
 *
 * ## 与「会话后端」是两回事
 *
 * 会话的 `agent_kind` 建完不可更换（上下文归后端自己管）。`selectedAgentKind`
 * （`store/backends.ts`）是「一个都不勾」时的会话归属回退值；勾了 agent 时归属
 * 由本轮选择推导（见 `store/turn.ts`）。本 slice 的 `answerAgents` 决定**这一轮问
 * 哪几家**，可以逐轮改：多答是「同一问题拿几份意见」，不是「换脑子」。
 *
 * ## 模型与勾选分开存
 *
 * `answerModels` 只记「律师显式指定过的模型」。后端清单还没到（`models` 为空）时
 * 依然可以记：真正决定发不发 `model` 的是 `store/turn.ts` 的
 * `resolveAnswerSpecs`——所以清单短暂缺失不会把已选的模型吞掉。
 *
 * ## 上限
 *
 * {@link MAX_ANSWERS} 与后端同口径；超出的选择在这里就被拒掉（UI 也会置灰），
 * 否则请求会在后端 400，而那时用户已经敲了回车。
 */

import {
  readStoredAnswerAgents,
  readStoredAnswerModels,
  readStoredAnswerRoles,
  readStoredAnswerScopes,
  storeAnswerAgents,
  storeAnswerModels,
  storeAnswerRoles,
  storeAnswerScopes,
} from '../persistence'
import { MAX_ANSWERS } from '../domain'
import type { CopilotState } from '../types'
import type { Slice } from './slice'

export type AnswersSlice = Pick<
  CopilotState,
  | 'answerAgents'
  | 'toggleAnswerAgent'
  | 'answerModels'
  | 'setAnswerModel'
  | 'answerRoles'
  | 'setAnswerRole'
  | 'answerScopes'
  | 'setAnswerScope'
  | 'answerKbIds'
  | 'setAnswerKbIds'
  | 'hydrateAnswerSelection'
  | 'seedAnswerModel'
>

export const createAnswersSlice: Slice<AnswersSlice> = (set, get) => ({
  answerAgents: [],
  answerModels: {},
  answerRoles: {},
  answerScopes: {},
  answerKbIds: {},

  toggleAnswerAgent: (kind) => {
    const current = get().answerAgents
    if (current.includes(kind)) {
      // 取消：从清单移除即回到「未选择」（`[]` = 用会话默认后端单跑）
      const next = current.filter((k) => k !== kind)
      set({ answerAgents: next })
      storeAnswerAgents(get().sessionId, next)
      return
    }
    // 到顶后忽略新增（UI 已置灰；键盘/程序路径也不该放行，否则后端 400）
    if (current.length >= MAX_ANSWERS) return
    const next = [...current, kind]
    set({ answerAgents: next })
    storeAnswerAgents(get().sessionId, next)
  },

  setAnswerModel: (kind, model) => {
    const current = get().answerModels
    // 幂等：同一个模型重复选不写状态（菜单重渲染时不制造无意义的新对象）
    if ((current[kind] ?? '') === model) return
    const next = { ...current }
    // 空串 = 取消指定：删键而不是存空串，`resolveAnswerSpecs` 据此省略 `model` 字段
    if (model) next[kind] = model
    else delete next[kind]
    set({ answerModels: next })
    // 按会话落盘：刷新/切回来时不必重挑（见 persistence.readStoredAnswerModels）
    storeAnswerModels(get().sessionId, next)
  },

  setAnswerRole: (kind, role) => {
    const current = get().answerRoles
    if ((current[kind] ?? '') === role) return
    const next = { ...current }
    if (role) next[kind] = role
    else delete next[kind]
    set({ answerRoles: next })
    storeAnswerRoles(get().sessionId, next)
  },

  setAnswerScope: (kind, scope) => {
    const current = get().answerScopes
    if ((current[kind] ?? '') === scope) return
    const next = { ...current }
    if (scope) next[kind] = scope
    else delete next[kind]
    set({ answerScopes: next })
    storeAnswerScopes(get().sessionId, next)
  },

  setAnswerKbIds: (kind, kbIds) => {
    const cleaned = Array.from(new Set(kbIds.map((x) => x.trim()).filter(Boolean)))
    const current = get().answerKbIds
    const prev = current[kind] ?? []
    if (prev.length === cleaned.length && prev.every((v, i) => v === cleaned[i])) return
    const next = { ...current }
    if (cleaned.length > 0) next[kind] = cleaned
    else delete next[kind]
    set({ answerKbIds: next })
  },

  /**
   * 切会话时把该会话上次的**本轮选择**装回来：勾了哪几个 AI + 各用什么模型 + 各用什么角色。
   *
   * 两件事一起装：只装模型不装勾选，会出现「模型记着 qoder、这一轮却只跑会话默认」
   * 这种自相矛盾的界面。模型为空 = 还没选过 → 交给 {@link seedAnswerModel} 用
   * 服务端的 `llm_model`（最近一轮**实际**用过的）兜底。
   */
  hydrateAnswerSelection: (sessionId) => {
    const agents = readStoredAnswerAgents(sessionId).slice(0, MAX_ANSWERS)
    set({
      answerAgents: agents,
      answerModels: readStoredAnswerModels(sessionId),
      answerRoles: readStoredAnswerRoles(sessionId),
      answerScopes: readStoredAnswerScopes(sessionId),
    })
  },

  /**
   * 用服务端记录补默认值：**只在本地没有该栏选择时**生效。
   *
   * 顺序不能反：本地那条是「律师刚选的」，服务端那条是「上一轮实际跑的」。律师
   * 手选过就必须尊重手选，否则刷新一次就被"纠正"回旧模型，比不记住更糟。
   */
  seedAnswerModel: (kind, model) => {
    if (!kind || !model) return
    const current = get().answerModels
    if (current[kind]) return
    const next = { ...current, [kind]: model }
    set({ answerModels: next })
    storeAnswerModels(get().sessionId, next)
  },
})
