import type { WorkbenchDeal } from '../../../types'

/**
 * 合同「服务期」的跨组件判据（纯函数，无 React）。
 *
 * ═══ 为什么单独一个文件放一行判断 ═══
 * 同一条服务期在顾问页上会被**两个组件**画：页顶的周期轴（`NonLitTermBar` → `TermBar`）
 * 和「服务期与工作量」卡里的进度条。两处各写一遍 `!from || !to` 就等于埋两个口径——
 * 一旦哪天周期轴改成"只要起始日就画"，卡片那边不会跟着动，页面上就重新出现两条进度条。
 *
 * 放在 `detail/` 而不是某个 `.tsx` 里，是因为 `react-refresh/only-export-components`
 * 不允许组件文件再导出普通函数（打开热更新时会退化）。
 */

/** 合同字段里的服务期起止日是否齐全（**只看合同字段，不看名称推断**） */
export function contractTermFilled(deal: Pick<WorkbenchDeal, 'from' | 'to'>): boolean {
  return Boolean(deal.from && deal.to)
}

/**
 * 页顶周期轴能不能画出来。
 *
 * 它只认合同字段：起止日缺一就画不出比例，整条轴不渲染。卡内那条进度条正是靠
 * 「这里返回 false」来决定要不要顶上去兜底（名称推断出来的区间只在卡片里用）。
 */
export function canDrawTermBar(from: string, to: string): boolean {
  return Boolean(from && to)
}
