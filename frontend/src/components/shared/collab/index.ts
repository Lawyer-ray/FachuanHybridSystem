/**
 * 协作在场共用件的出口。
 *
 * 两个以上 feature 都要用到它（工作台文档卡头部 + 演示舞台），才上提到 shared；
 * 消费方只从这里引，不穿透内部文件（见 docs/harness/frontend/index.md「归属与提权硬规则」）。
 */

export { CollabPresence } from './CollabPresence'
export type { CollabMember } from './types'
