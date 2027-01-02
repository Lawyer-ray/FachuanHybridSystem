/**
 * store slice：收件人（Bot）选择——「这一摊活儿交给谁」。
 *
 * ## 为什么进 store 而不是组件本地 state
 *
 * 选择在 header 的收件人选择器里发生，真正用它的是 `store/turn-send.ts` 建会话
 * 那一刻（`POST agent/sessions` 的 `bot_id`）——跨组件、跨时机，和
 * `selectedAgentKind`（见 store/backends.ts）同一条理由。
 *
 * ## 语义：绑「下一个新会话」，不是给当前会话换人
 *
 * `bot_id` 与 `agent_kind` 一样**只在建会话时生效**：后端拿 Bot 的
 * `agent_kind` / `model` 落到新会话上。改 Bot 的后端影响不到
 * 已建的会话。所以这个槽有三种取值：
 *
 * - `null`：不指定（裸会话，后端走部署默认）——也是**每个新对话的初值**；
 * - 某条 Bot 的 id：下一个建出来的会话归它；
 * - 切到某个已绑定 Bot 的会话时：由会话自己的 `bot_id` 回填（见
 *   `hooks/use-active-session.ts`），header 因此能显示「本案 · <Bot 名>」而不是
 *   只说「本案」。
 *
 * 回填放在 hook 而不是 `switchSession`：`switchSession(id)` 手里只有 id，会话的
 * `bot_id` 只在会话列表缓存里（与会话标题 / `agent_kind` / 上一轮模型同一份，
 * 那三项也都由那个 hook 派生）。store 不新开一条「拉单个会话」的请求只为拿它。
 *
 * ## 不写 localStorage
 *
 * Bot 是**会话的属性**（不是浏览器偏好）：刷新后由上面那条回填按会话恢复，
 * 而新对话本来就该从「不指定」起步——把上一次的选择持久化下来，等于让律师在
 * 另一个业务范围里莫名其妙地继承上一个案子的跑法。
 */

import { MAX_ANSWERS } from '../domain'
import { storeAnswerAgents, storeAnswerModels, storeAnswerRoles, storeAnswerScopes } from '../persistence'
import type { CopilotState } from '../types'
import type { Slice } from './slice'

export type BotSlice = Pick<
  CopilotState,
  | 'selectedBotId'
  | 'selectBot'
  | 'roundtableBots'
  | 'activeTeamId'
  | 'activeTeamReviewerIds'
  | 'activeTeamRubricId'
  | 'toggleRoundtableBot'
  | 'applyBotTeam'
  | 'clearRoundtable'
>

export const createBotSlice: Slice<BotSlice> = (set, get) => ({
  selectedBotId: null,
  roundtableBots: [],
  activeTeamId: null,
  activeTeamReviewerIds: [],
  activeTeamRubricId: '',

  selectBot: (id) => {
    // 同一个值不写：这个槽同时被「用户点选」与「按会话回填」两条路径写，
    // 值没变时返回同一个 state 对象，zustand 靠引用相等跳过通知（同 withActiveRuns 口径）
    if (get().selectedBotId === id) return
    // 新对话显式换收件人时，不让上次的多栏/模型偏好覆盖 Bot。会话回填不触碰用户逐栏选择。
    if (id && !get().sessionId) {
      storeAnswerAgents(null, [])
      storeAnswerModels(null, {})
      storeAnswerRoles(null, {})
      storeAnswerScopes(null, {})
      set({
        selectedBotId: id,
        roundtableBots: [],
        activeTeamId: null,
        activeTeamReviewerIds: [],
        activeTeamRubricId: '',
        answerAgents: [],
        answerModels: {},
        answerRoles: {},
        answerScopes: {},
        answerKbIds: {},
      })
      return
    }
    set({ selectedBotId: id })
  },

  toggleRoundtableBot: (bot) => {
    const current = get().roundtableBots
    const exists = current.some((item) => item.bot_id === bot.bot_id)
    if (exists) {
      set({
        roundtableBots: current.filter((item) => item.bot_id !== bot.bot_id),
        activeTeamId: null,
      })
      return
    }
    if (current.length >= MAX_ANSWERS) return
    set({
      roundtableBots: [...current, bot],
      activeTeamId: null,
    })
  },

  applyBotTeam: (team, allBots) => {
    const byId = new Map(allBots.map((b) => [b.bot_id, b]))
    const producers = team.producer_bot_ids
      .map((id) => byId.get(id))
      .filter((item): item is NonNullable<typeof item> => Boolean(item))
      .slice(0, MAX_ANSWERS)
    set({
      roundtableBots: producers,
      activeTeamId: team.team_id,
      activeTeamReviewerIds: [...team.reviewer_bot_ids],
      activeTeamRubricId: team.rubric_id || '',
    })
  },

  clearRoundtable: () => {
    set({
      roundtableBots: [],
      activeTeamId: null,
      activeTeamReviewerIds: [],
      activeTeamRubricId: '',
    })
  },
})
