/**
 * 兼容出口：组件已上提到 `components/shared/OaLoginDialog`。
 *
 * 上提理由：当事人 360 的利冲检查也要这条「登录态失效 → 扫码 → 自动重查」的链路，
 * 而 party 与 workbench 之间已有反向依赖，互相 import 会成环。这里只做转发，
 * 让两处仍在用的 import 路径不必改动。
 */
export { OaLoginDialog } from '@/components/shared/OaLoginDialog'
