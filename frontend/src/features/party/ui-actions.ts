/**
 * 当事人域（当事人库 `/clients` + 当事人 360 `/clients/:id`）的 UI 动作实现 ——
 * 约定文件（`ui-tools/discover.ts` 用 glob 扫这一层）。
 *
 * ## 为什么实现在页面侧
 *
 * 这三条动作动的都是**页面自己的 React state**：建档弹窗开着、速览抽屉看的是哪一个
 * 当事人、补料上传链接弹窗开着。弹窗的开与关只属于那一页——copilot 的执行层既不该知道
 * `PartyPreviewSheet` 收哪些 props，也不该为了一个新页面的动作改一次自己的代码。
 *
 * ## 为什么只 dispatch 一个窗口事件、不在这里改 state
 *
 * 执行器可能在 copilot 那一侧跑（面板和页面是两个 chunk），而 state 在页面组件里。
 * `window` 事件是两边都认识的唯一接口（与 `workbench/ui-actions.ts` 的
 * `PHASE_DESIGN_APPLY_EVENT`、`material-prep/ui-actions.ts` 的 `PACK_STATUS_CHANGED_EVENT`
 * 同一套模式）：页面收到事件后自己开门，执行器不碰 DOM、不碰弹窗、不碰数据。
 *
 * ## 为什么「只是开个界面」也要回一句 detail
 *
 * `detail` 是模型看到的唯一一句话。这三条都**不建档、不生成链接、不发消息**：
 * 写成「已新建当事人」「已生成补料链接」会让模型把「弹窗开了」汇报成既成事实。
 */

import type {
  PageUiAction,
  UiActionRequest,
  UiToolOutcome,
  UiToolPorts,
} from '@/features/copilot/ui-tools/contract'

/**
 * 执行器 → 当事人页面的广播事件。
 *
 * 用 `party:` 前缀而不是把工具名当事件名：事件是**页面内部**的约定（两个页面都监听这一条，
 * 各自认自己做得了的那几件事），与清单里的工具名（`ui_party_open_preview`）是两件事。
 * 把两者拼成同一个字符串，会让「改工具名」看起来像能顺手改事件名。
 */
export const PARTY_UI_ACTION_EVENT = 'party:ui-action'

/** 页面要干的三件事；`PartyUiActionDetail.action` 就是它 */
export type PartyUiActionKind = 'open-create' | 'open-preview' | 'open-share-link'

/**
 * 广播载荷。
 *
 * `id` 只有两条「针对某个当事人」的动作才带：建档弹窗开的是空表单，带一个 id 进去
 * 会被页面读成另一种动作（预填某个当事人）。
 */
export interface PartyUiActionDetail {
  action: PartyUiActionKind
  /** 当事人 id（`open-preview` / `open-share-link` 必带；`open-create` 不带） */
  id?: number
}

/**
 * 当事人 id 的守卫：正整数才算数。
 *
 * schema 校验是 `registry.validateArgs` 的事（清单的 `argsSchema` 是唯一真相），这里不抄第二遍；
 * 但 `args` 的类型是 `Record<string, unknown>`，直接 `args.id as number` 就是把守卫写成断言。
 * 挡的也不是「模型乱填」（registry 已经拦了），而是灰度期旧前端 / 挂起队列里经过一轮
 * JSON 往返的参数（与 `material-prep/ui-actions.ts` 同一口径）。
 */
function parsePartyId(id: unknown): number | null {
  return typeof id === 'number' && Number.isInteger(id) && id > 0 ? id : null
}

/** 把「页面要干的事」播出去，并把给模型的那句话一起返回（三条动作共用一次广播） */
function broadcast(detail: PartyUiActionDetail, ports: UiToolPorts, message: string): UiToolOutcome {
  ports.dispatch(PARTY_UI_ACTION_EVENT, detail)
  return { ok: true, detail: message }
}

/** 打开某个当事人的界面（右侧速览抽屉 / 补料上传链接弹窗） */
function openForParty(
  kind: Extract<PartyUiActionKind, 'open-preview' | 'open-share-link'>,
  args: Record<string, unknown>,
  ports: UiToolPorts,
): UiToolOutcome {
  const id = parsePartyId(args.id)
  if (id === null) {
    return {
      ok: false,
      code: 'invalid_args',
      message: `当事人 id 不合法：${JSON.stringify(args)}（要正整数；id 从当事人检索或页面状态里拿，不要自己编）`,
    }
  }
  // 两条动作只差「开哪扇门」，参数守卫与失败分类本就该一模一样：分开写迟早出现
  // 「改了一条的 id 校验、另一条没改」。
  const message =
    kind === 'open-preview'
      ? `已打开当事人 #${id} 的速览抽屉`
      : `已打开当事人 #${id} 的补料上传链接弹窗（链接还没生成，等律师点生成）`
  return broadcast({ action: kind, id }, ports, message)
}

/** 工具名 → 页面要干的事。队列（`useUiPendingAction`）与事件监听共用这一张表 */
const KIND_BY_TOOL: Record<string, PartyUiActionKind> = {
  ui_party_open_create: 'open-create',
  ui_party_open_preview: 'open-preview',
  ui_party_open_share_link: 'open-share-link',
}

/**
 * 「先跳过去再由本页执行」的队列载荷 → 页面事件 detail。
 *
 * 队列里存的是**请求**（工具名 + args），页面认的是**动作**（kind + id）：两者之间的
 * 翻译只写在这里，否则两个页面各自写一份 `switch (request.action)`，改名时必漏一处。
 * 不认识的工具名返回 `null`——队列里可能有本页不该管的动作。
 */
export function partyActionFromRequest(request: UiActionRequest): PartyUiActionDetail | null {
  const action = KIND_BY_TOOL[request.action]
  if (!action) return null
  const raw = request.args?.id
  const id = typeof raw === 'number' && Number.isInteger(raw) && raw > 0 ? raw : undefined
  return { action, ...(id == null ? {} : { id }) }
}

export const uiActions: readonly PageUiAction[] = [
  {
    action: 'ui_party_open_create',
    // 无参数：档案字段由律师在弹窗里填（也没有「预填某个人」这回事）
    execute: (_args, ports): UiToolOutcome =>
      broadcast({ action: 'open-create' }, ports, '已打开当事人建档弹窗（表单还没填、也没有落库）'),
  },
  {
    action: 'ui_party_open_preview',
    execute: (args, ports): UiToolOutcome => openForParty('open-preview', args, ports),
  },
  {
    action: 'ui_party_open_share_link',
    execute: (args, ports): UiToolOutcome => openForParty('open-share-link', args, ports),
  },
]
