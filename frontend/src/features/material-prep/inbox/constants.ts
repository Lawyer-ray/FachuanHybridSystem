import { getApiBaseUrl } from '@/lib/api'
import type { InboxRow, InboxSourceFilter, InboxSourceTab } from './types'

/**
 * 收件箱页常量。
 *
 * 来源档位的值是后端 source_type 多值串（逗号分隔，list_messages 已支持多值）。
 * 顺序按「律师每天真正要看的优先级」排：法院送达在最前（有开庭/举证期限，
 * 漏了要担责）。
 *
 * **不再有「材料包」档位**：材料包已升为一级导航（见 `../stages.ts`），
 * 它的三种状态就在那支下面；再在收件箱留一个来源档位属于层级错置，
 * 还会让同一份上传在两处重复出现。
 *
 * **「法院短信」不可选（`selectable: false`）**：它是短信转发 / admin 录入进
 * `automation_courtsms` 表的，收件箱读的 `message_hub_inboxmessage` 里没有它的数据，
 * 选中只会到一个永远空的档位（见 `INBOX_EMPTY_GUIDE`）。所以它不进来源菜单。
 *
 * 但**条目本身不能删**，理由是类型完备而不是「历史深链接」——实际没有 `?source=`
 * 解析器（档位初值只来自 `resolveInitialInboxSource()`），所以 `court_sms` 在前端
 * UI 上已经不可达。但它仍是 `InboxSourceFilter` 联合的合法成员：
 * `INBOX_SYNC_SPEC` 是按该联合做的穷尽映射（少一个键就编译报错），
 * 而「全部」档的请求白名单（`INBOX_ONLY_SOURCE_TYPES`）仍会拉回短信行。
 * 所以清单里保留它 = 让「一个合法值总叫得出名字」，不是给 UI 留入口。
 */
export const INBOX_SOURCE_TABS: InboxSourceTab[] = [
  { key: 'all', label: '全部' },
  { key: 'court', label: '一张网' },
  // 旧「一张网收件箱 / 一张网通知」已并入 「一张网」(court)：迁移 0026 把存量来源与
  // 消息都归到 court 下，旧档位留在类型里只为「合法值总叫得出名字」+ 历史数据仍可筛选。
  { key: 'court_inbox', label: '一张网收件箱', selectable: false },
  { key: 'court_message', label: '一张网通知', selectable: false },
  { key: 'imap', label: '邮箱' },
  { key: 'court_sms', label: '法院短信', selectable: false },
]

/** 进入来源菜单的档位（顺序即菜单顺序）。唯一的过滤点在常量这里，组件不自己筛。 */
export const INBOX_SELECTABLE_SOURCES: InboxSourceTab[] = INBOX_SOURCE_TABS.filter(
  (tab) => tab.selectable !== false,
)

/**
 * 档位 → 中文名。唯一的档位名真相。
 *
 * 来源菜单的标题、同步按钮的可访问名都走这里。不能只用「可选档位」那张表去查：
 * `court_sms` 不在菜单里、但仍是合法值（见上方注释），查不到就会退化成硬编码。
 */
export function inboxSourceLabel(source: InboxSourceFilter): string {
  return INBOX_SOURCE_TABS.find((tab) => tab.key === source)?.label ?? '全部'
}

/** source_type → 中文来源标签（行内小徽章用；未知来源回原位展示原值） */
export const SOURCE_LABEL: Record<string, string> = {
  court: '一张网',
  court_inbox: '一张网收件箱',
  court_message: '一张网通知',
  imap: '邮箱',
  court_sms: '法院短信',
  court_schedule: '开庭排期',
  manual_upload: '材料包',
  client_upload: '客户上传',
}

/** source_type → 徽章配色（法院类用醒目色，其余中性） */
export const SOURCE_BADGE: Record<string, string> = {
  court: 'border-status-blue/30 bg-status-blue-bg text-status-blue',
  court_inbox: 'border-status-blue/30 bg-status-blue-bg text-status-blue',
  court_message: 'border-status-blue/30 bg-status-blue-bg text-status-blue',
  court_sms: 'border-status-blue/30 bg-status-blue-bg text-status-blue',
  court_schedule: 'border-status-blue/30 bg-status-blue-bg text-status-blue',
  manual_upload: 'border-border bg-secondary text-secondary-foreground',
  client_upload: 'border-border bg-secondary text-secondary-foreground',
  imap: 'border-border bg-secondary text-secondary-foreground',
}

/** 时间分组：今天 / 昨天 / 本周 / 更早（分组标题文案） */
export const TIME_GROUP_LABEL = {
  today: '今天',
  yesterday: '昨天',
  week: '本周',
  earlier: '更早',
} as const

/** 已读态在列表里的视觉：未读行左侧色条 + 主题加粗 */
export const UNREAD_ACCENT = 'bg-status-blue'

/** 空态文案（按筛选条件不同给不同提示，避免「收件箱是空的」误导） */
export function emptyHint(opts: { unreadOnly: boolean; search: string; allEmpty: boolean }): string {
  if (opts.search.trim()) return `没有匹配「${opts.search.trim()}」的消息`
  if (opts.unreadOnly) return '没有未读消息'
  if (opts.allEmpty) return '收件箱是空的'
  return '这一分类下暂无消息'
}

/** 行内副标题：发送人 + 来源。法院消息的发件人常带承办法官，形如「某某人民法院（张某某）」，
 *  原样展示即可——who 与 source 相同（邮箱来源常见）时去重，避免「A · A」。 */
export function rowSubtitle(row: InboxRow): string {
  const who = row.sender?.trim()
  const source = row.source_name?.trim()
  if (who && source && who !== source) return `${who} · ${source}`
  return who || source || ''
}

// ── 同步按钮 ──────────────────────────────────────────────
//
// 同步按钮在工具栏右端那一组（搜索框右侧），与来源菜单同一条工具栏，作用于
// **当前选中的档位**——这是它必须待在那条工具栏的唯一理由。放到顶栏（一级阶段行）会和筛选状态脱节：用户选着「邮箱」
// 却不知道点顶栏的同步是同步全部还是邮箱，这个歧义一定会变成投诉。
//
// 按钮**只显示图标**（不再写「同步一张网」）：当前档位已经由来源菜单的标题表达了，
// 再写一遍就是同一事实两处编码。可访问名仍带档位（`aria-label="同步一张网"`），
// 鼠标悬停也有完整文案——看得见的人不缺信息，读屏的人也不缺。
//
// court_schedule（开庭排期）不出现在任何具体档位的同步目标里：日程没有
// 「拉一封新消息」的语义，继续靠后台定时跑。只有「全部」会连带带上它。

/** 同步目标：'all' 走 sync-all 接口，字符串数组走逐个来源接口，null 表示该档位不可同步 */
export type SyncTarget = 'all' | readonly string[] | null

/**
 * 一个档位的同步规格。
 *
 * **这里没有 label**：档位中文名只有一个真相——`inboxSourceLabel()`（同样查
 * `INBOX_SOURCE_TABS`）。以前这里又存一份 `label`，菜单标题和按钮可访问名各读一份，
 * 改名时漏一处就会出现「菜单写 X、按钮念 Y」。
 *
 * 「能不能同步」也不靠 label 是否为 null，而是 `target === null`——这是唯一的判据，
 * `useSyncSources` 的 `enabled` 就是从这里推的。
 */
export interface SyncSpec {
  /** 同步哪些 source_type；'all' 表示全部来源，null 表示该档位不可同步 */
  target: SyncTarget
  /** 不可同步时给用户看的原因（同时用作置灰按钮的可访问名） */
  disabledReason?: string
}

/**
 * 档位 → 同步目标。顺序与 INBOX_SOURCE_TABS 对齐。
 *
 * 「全部」用 sync-all 而不是逐个调用：后端已在其内部做了可见性收敛
 * （安全审计 IDOR 修复），前端逐个调等于重写一遍权限逻辑，还要 N 次请求。
 * 具体档位才逐个调——因为 sync-all 不支持按 source_type 过滤。
 */
export const INBOX_SYNC_SPEC: { [K in InboxSourceFilter]: SyncSpec } = {
  all: { target: 'all' },
  court: { target: ['court'] },
  court_inbox: { target: ['court_inbox'] },
  court_message: { target: ['court_message'] },
  imap: { target: ['imap'] },
  // 法院短信没有 MessageSource：它是短信转发/admin 录入进 CourtSMS 表的，
  // 不存在「拉取」动作，因此这个档位不可同步（按钮置灰 + 说明原因）。
  court_sms: { target: null, disabledReason: '短信无需同步' },
}

// ── 空态的专门指引 ────────────────────────────────────────
//
// 有些档位的「空」不是「暂无消息」，而是「这条通路还没接进来」。两者必须
// 分开表达：前者用户等一等就有，后者等一辈子也不会有，笼统写「暂无消息」
// 会让人反复刷新、甚至报「页面坏了」。
//
// 法院短信就是后者：短信数据存在 automation_courtsms 表（由短信转发 / admin
// 录入产生），而收件箱列表读的是 message_hub_inboxmessage 表，两张表目前
// 没有打通。在打通之前，这个档位永远为空——所以直接告诉用户去哪看。

export interface InboxEmptyGuide {
  title: string
  description: string
  /** 管理入口（绝对 URL，后台在另一个端口） */
  href?: string
  linkText?: string
}

/**
 * 后端 admin 根地址。
 *
 * admin 与 api 同源（都在 8002），所以直接由 API base 推导：去掉末尾的
 * `/api/v1` 就是根。API base 为相对路径（'/api/v1'）时说明走同源代理，
 * 此时 admin 也用相对路径，交给 nginx 转发。
 *
 * 不引入新的 env 变量：多一个变量就多一处线上配错的机会，而这里的信息
 * 完全能从已有的 base 推导出来。
 */
function adminBase(): string {
  const apiBase = getApiBaseUrl()
  return apiBase.endsWith('/api/v1') ? apiBase.slice(0, -'/api/v1'.length) : apiBase
}

/**
 * 「这条通路没接进来」的一句话说明。
 *
 * 两个地方要用同一句：来源菜单底部那行静态说明（就在这里给），以及选中该档位时的
 * 空态引导标题。以前它们在两处各写一份，措辞已经漂过一个「暂」字。
 */
export const COURT_SMS_UNAVAILABLE_NOTE = '法院短信暂未接入收件箱'

export const INBOX_EMPTY_GUIDE: Partial<Record<InboxSourceFilter, InboxEmptyGuide>> = {
  court_sms: {
    title: COURT_SMS_UNAVAILABLE_NOTE,
    description: '短信数据在「法院短信」中管理，收件箱列表暂不读取该来源。',
    href: `${adminBase()}/admin/automation/courtsms/`,
    linkText: '前往法院短信管理',
  },
}
