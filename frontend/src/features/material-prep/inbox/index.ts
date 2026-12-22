/**
 * 收件箱子域出口。
 *
 * 收件箱是 material-prep 域内部的**一个视图**（流水线第一段），不再是独立
 * feature：它与材料包共享预处理的页面外壳、上传动作与拖放层。跨 feature 只应
 * 从 `@/features/material-prep` 取需要的东西，不穿透到本目录。
 */
export { InboxView } from './components/InboxView'
/** 单条消息的可读内容（正文 + 附件 + 进材料预处理/转包动作）。
 *  首页收件箱卡的「就地展开」消费它，与收件箱页的抽屉共用同一份实现，
 *  尤其是附件必须走一次性下载票据那条路径，不能各写一份。 */
export { MessageContent } from './components/MessageContent'
export type { MessageContentRow } from './components/MessageContent'
export { INBOX_LIST_KEY, INBOX_COUNTS_KEY, listInbox, listInboxCounts, getInboxMessage, setReadState, convertToPack } from './api'
/**
 * 只导出 `SOURCE_LABEL`（单条消息的来源中文名）。
 *
 * **不再导出 `INBOX_SOURCE_TABS`**：它里面含 `selectable: false` 的档位（法院短信），
 * 而 `selectable` 是可选字段——谁拿全量清单直接 map 成菜单，照样能编译通过、
 * 照样渲染出一个永远空的死档位。要菜单选项必须用 `INBOX_SELECTABLE_SOURCES`
 * （从 `./constants` 直引，域内组件现在就是这么用的）。
 * 等真出现跨 feature 的消费方，再把那个符号加进本出口，并带名字上的约束。
 */
export { SOURCE_LABEL } from './constants'
export { groupByTime, countUnread, filterRows } from './domain'
export type { InboxRow, InboxDetail, InboxAttachment, InboxSourceFilter } from './types'
export { packIdOf, canConvert, isPackSource } from './types'
