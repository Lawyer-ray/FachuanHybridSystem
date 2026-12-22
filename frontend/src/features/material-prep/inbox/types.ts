import type { components } from '@/types/api-schema'

/**
 * 收件箱页数据模型。
 *
 * 一律取 openapi 生成物再按需要收窄，不手抄字段（与 material-prep/types.ts 同口径）。
 */

/** 收件箱列表行（生成物 InboxMessageOut）。
 *
 *  att/转材料包等字段在生成物里已声明；生成物对后端带默认值的字段标成可选，
 *  这里统一归一化为必有——后端 Schema 有默认值即恒返回，前端不必到处 `?? `。
 */
export type InboxRow = components['schemas']['InboxMessageOut']

/** 消息详情（含正文纯文本/HTML 与附件元信息） */
export type InboxDetail = components['schemas']['InboxMessageDetailOut']

/** 单个附件元信息 */
export type InboxAttachment = components['schemas']['AttachmentMeta']

/** 标记已读接口的返回（生成物 ReadStateOut） */
export type ReadStateResult = components['schemas']['ReadStateOut']

/** 转材料包接口的返回（生成物 ConvertOut）：pack_id 即新生成（或已存在）的材料包消息 id */
export type ConvertResult = components['schemas']['ConvertOut']

/**
 * 台账里的一条认案候选（生成物 ReturnedFilingCandidateOut）。
 *
 * 生成物只声明了 `case_id`：后端的候选已经能指向「项目 / 合同」
 * （`target_kind='contract'` + `contract_id`），否则律师看到的候选清单里那几项
 * 既点不中、也提交不了。这两个字段是**本地扩展的可选字段**，不改原有字段名与类型。
 */
export type ReturnedFilingCandidate = components['schemas']['ReturnedFilingCandidateOut'] & {
  /** `case`（缺省）/ `contract`：这一项该归到案件还是项目 */
  target_kind?: string
  /** `target_kind='contract'` 时的项目 id */
  contract_id?: number | null
}

/** 回传件归位台账的一条（生成物 ReturnedFilingOut；candidates 项本地扩了 target_kind/contract_id） */
export type ReturnedFiling = Omit<components['schemas']['ReturnedFilingOut'], 'candidates'> & {
  candidates: ReturnedFilingCandidate[]
}

/**
 * 收件箱的来源筛选档位。
 *
 * **不再包含 manual_upload / client_upload**：材料包已升为一级导航
 * （见 `../stages.ts`），在收件箱里再留一个「材料包」档位既冗余，
 * 也会让同一份上传在收件箱与「待处理」里各出现一次、角标互相矛盾。
 *
 * 收件箱现在只收「外来」消息：法院送达、邮箱、法院短信。
 */
export type InboxSourceFilter = 'all' | 'court' | 'imap' | 'court_sms'

/**
 * 收件箱列表请求实际带上的 source_type 值（逗号分隔多值）。
 *
 * 为什么 `all` 要显式列出而不是不传：不传 = 后端返回**全部来源**，其中包含
 * manual_upload / client_upload——那些是「材料包」，属于一级导航的另一支，
 * 不该混进收件箱（否则同一份材料两处都能看到，两处角标也对不上）。
 */
export const INBOX_ONLY_SOURCE_TYPES = 'court,imap,court_sms'

/** 来源筛选档位定义（顺序即来源菜单渲染顺序） */
export interface InboxSourceTab {
  key: InboxSourceFilter
  label: string
  /**
   * 该档位能否被用户选中（默认可以）。
   *
   * `false` 表示「值仍然合法、但不进来源菜单」：数据源还没接通（法院短信）。
   * 为什么还留在清单里而不是直接删：它是 `InboxSourceFilter` 联合的合法成员，
   * 而 `INBOX_SYNC_SPEC` 是按该联合做的穷尽映射（少一个键就编译报错）、「全部」档的
   * 请求白名单也仍会拉回短信行。所以清单要能回答「这个值叫什么名字」。
   * 把「可选」写成显式字段、而不是让每个消费方自己 filter：过滤只应该在常量里发生一次。
   */
  selectable?: boolean
}

/**
 * 单条消息的「可进入材料预处理」判定。
 *
 * manual_upload / client_upload 本身就是材料包 → 直接进阅读器；
 * 其余来源需先走 /convert 把附件搬成材料包。已转过（converted_message_id 非空）
 * 的也直接进，不重复搬运。
 *
 * 参数只收三个判定真正需要的字段（`PackJudgement`），不收完整 InboxRow：
 * 首页收件箱卡用的是一份 Pick 投影（只声明得用到的字段），让这些函数接受
 * 结构兼容的最小类型，比让调用方 `as` 成一条假完整行安全得多。
 */
export interface PackJudgement {
  id: number
  source_type: string
  has_attachments: boolean
  converted_message_id?: number | null
}

/**
 * 收件箱消息内容组件（正文 + 附件 + 底部动作）需要的最小行形状。
 *
 * 不收完整 InboxRow —— 首页收件箱卡拿到的是 Pick 投影，硬要求完整行
 * 就会逼调用方写 `as` 假行（当初就是那么干的），假行一多，转包/下载判定
 * 就会因漏字段而静默出错。
 */
export type MessageContentRow = PackJudgement & {
  is_read?: boolean
}

export function packIdOf(row: PackJudgement): number | null {
  const isPack = row.source_type === 'manual_upload' || row.source_type === 'client_upload'
  if (isPack) return row.id
  return row.converted_message_id ?? null
}

/** 消息是否属于「已有材料包」（无需转换即可进材料预处理） */
export function isPackSource(row: PackJudgement): boolean {
  return row.source_type === 'manual_upload' || row.source_type === 'client_upload'
}

/** 能否转材料包：有附件 + 非材料包来源 + 尚未转过 */
export function canConvert(row: PackJudgement): boolean {
  return row.has_attachments && !isPackSource(row) && !row.converted_message_id
}

/**
 * 能否「归档到本地文件夹」：只有**邮箱**消息 + 有附件。
 *
 * 归档做的是「按邮件内容判断事由 → 在来源配置的根目录下建「日期-事由」文件夹 →
 * 复制附件」（后端要先 OCR 再问模型），语义只对邮件成立；一张网送达有自己的
 * 归宿（转材料包 / 提交短信流程），法院短信没有附件可搬，材料包本身就是产物。
 * 没有附件时后端也会拒绝——复制 0 个文件的文件夹不是归档。
 */
export function canArchive(row: Pick<PackJudgement, 'source_type' | 'has_attachments'>): boolean {
  return row.source_type === 'imap' && row.has_attachments
}

/**
 * 一条消息里「转材料包时被跳过」的附件（`convert_skipped` 非空者）。
 *
 * 为什么要有它：客户发 5 份、进包只有 4 份时，界面上唯一的证据就是后端写回
 * 源消息的这份标记；没有它，包只是安静地少了几份文件，律师永远不知道去哪找。
 *
 * **只认 `convert_skipped`，不拿 `attachment_count` 与 `attachments.length` 的差去猜**：
 * 两者不一致更常见的原因是「后端说有附件、元信息还没同步」，那与「元信息在、
 * 但这次没搬过去」是两件不同的事，猜错会把正常消息也标成缺件。
 *
 * 公开投影里只有 `at` / `code`（`code` 是异常类名）：取回失败的原始消息里带着
 * 签名下载地址，不下发浏览器。所以这里只判「有没有」，失败类型由展示层读 `code`。
 */
export function skippedAttachmentsOf(
  attachments: readonly InboxAttachment[] | null | undefined,
): InboxAttachment[] {
  if (!attachments) return []
  return attachments.filter(
    (att) => att.convert_skipped != null && Object.keys(att.convert_skipped).length > 0,
  )
}

/** 卷宗状态徽标的两种调性：已存入（绿色）/ 等律师选案件（琥珀） */
export interface ReturnedBadge {
  tone: 'done' | 'wait'
  text: string
}

/**
 * 回传件停在「待人工选案件」时给律师看的一句话：不同缘由处置完全不同，不能混成
 * 「认不出案件」——版本不一致时案子其实已经认出来了，要律师确认的是版本而不是找案。
 */
export function reviewPromptOf(filing: ReturnedFiling): string {
  if (filing.review_reason === 'version_drift') {
    const name = filing.case_name ? `《${filing.case_name}》` : ''
    return `盖章件与${name}卷宗里的当前版本对不上（客户可能盖的是旧版）。如仍要存入，请选择目标并确认。`
  }
  if (filing.review_reason === 'ambiguous_target') {
    return '系统认出了多个可能的案件/项目，需要你指定一个。选好后按已拆好的分段存入卷宗。'
  }
  return '没能认出这份回传件属于哪个案件或项目。请选择目标，系统会按已拆好的分段存入卷宗。'
}

/** 徽标文案最多显示几个字：收件箱主题行本来就窄，案件名一长就把主题挤没了 */
const RETURNED_BADGE_MAX_CHARS = 12

/**
 * 一条消息的归位徽标；无台账 / 台账已失败时返回 null（不展示）。
 *
 * 为什么再比一次 `inbox_message_id`：台账按页批量取回后挂在 `Record<消息 id, 台账>` 上，
 * 传进来的是哪一条只靠调用方查表——查错了会把别人的案件名贴上这一行，
 * 而这两件事在界面上完全看不出来。纯函数里比一次是最后一道闸。
 */
export function returnedBadgeOf(
  row: Pick<InboxRow, 'id'>,
  filing: ReturnedFiling | undefined,
): ReturnedBadge | null {
  if (filing == null || filing.inbox_message_id !== row.id) return null
  if (filing.status === 'filed') {
    const text = filing.case_name || '已存入卷宗'
    const short =
      text.length > RETURNED_BADGE_MAX_CHARS ? `${text.slice(0, RETURNED_BADGE_MAX_CHARS)}…` : text
    return { tone: 'done', text: short }
  }
  if (filing.status === 'needs_confirm') {
    const count = filing.candidates.length
    return { tone: 'wait', text: count > 0 ? `待选案件（${count} 个候选）` : '待选案件' }
  }
  return null
}
