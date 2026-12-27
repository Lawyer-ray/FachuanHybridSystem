/**
 * 单条收件箱消息内容的**首屏专用小出口**。
 *
 * 为什么不走 `@/features/material-prep` 桶出口：桶里静态 re-export 着 `DeskPage`，
 * 而材料预处理域静态引着 `@/lib/pdf`（pdfjs-dist ~436KB 独立 chunk）。首页收件箱卡
 * （`features/home/components/InboxCard.tsx`）只要这一个组件，经桶出口取就会把整个
 * 域连同 pdf.js 钉进首页 chunk 的静态依赖——实测首页冷加载因此多下 pdf 436K +
 * material-prep 329K + lib 161K（共 925.6KiB / 2,385KiB 首屏）。
 *
 * 所以首页只走这里；桶出口仍保留同名导出供收件箱页等已在材料预处理域内的消费方使用，
 * 两处是同一个组件（`inbox/components/MessageContent`），不会漂移。
 */
export { MessageContent as InboxMessageContent } from './inbox/components/MessageContent'
export type { MessageContentRow } from './inbox/components/MessageContent'
