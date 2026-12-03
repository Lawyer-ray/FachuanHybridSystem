/**
 * 过场卡的插图入口：一个 `art` 键换一张纯 SVG 画面（无外链图片、无动图、无动画库）。
 *
 * ## 画什么
 *
 * **画旧工具里的现场**，不画流程图、不画图标组、不画「图标 + 箭头 + 短语」的信息图：
 * 歪七扭八的扫描件、同一行当事人被录三遍、盖章回传件上的空洞与偏位、手抄的案号、
 * 空着的档案盒、圈在日历上的到期日。评委每天就在这些东西里找东西，不需要任何解释。
 *
 * ## 为什么拆成六个文件
 *
 * 前端 450 行硬红线（`max-lines`）：六张图挤在一个文件里是 617 行，过不去。
 * 拆法按"一张图一个文件"，共享件（调色、动效表、两个绘图原语）在 `act-card-art/shared.tsx`，
 * **动效纪律也写在那里**（≤5s、跑完即静、`prefers-reduced-motion` 全关）。
 *
 * ## 动效只有右半边
 *
 * 左边文案一个字都不动；动的是"这件事有多烦"本身——纸一叠叠落下来、同一行当事人被填三遍、
 * 红笔把金额圈出来、到期日被笔圈住。卡不会因为动效晚散场：散场永远由人点。
 */

import { DeadlineCalendar } from './act-card-art/deadline-calendar'
import { EmptyArchive } from './act-card-art/empty-archive'
import { PaperStack } from './act-card-art/paper-stack'
import { RepeatTyping } from './act-card-art/repeat-typing'
import { ReturnedCheck } from './act-card-art/returned-check'
import { SmsCopy } from './act-card-art/sms-copy'
import type { ActCardArtKey } from './cards'

export function ActCardArt({ art }: { art: ActCardArtKey }): React.ReactElement | null {
  if (art === 'paper-stack') return <PaperStack />
  if (art === 'repeat-typing') return <RepeatTyping />
  if (art === 'returned-check') return <ReturnedCheck />
  if (art === 'sms-copy') return <SmsCopy />
  if (art === 'empty-archive') return <EmptyArchive />
  if (art === 'deadline-calendar') return <DeadlineCalendar />
  return null
}
