/**
 * 当事人库 feature 的对外出口。
 * 其它 feature / app 层只应从这里引，不穿透内部目录（`eslint.config.js` 的
 * `no-restricted-imports` 只放行 `@/features/party`）。
 *
 * ═══ 为什么页面是静态出口（与 workbench 的 lazy 出口相反）═══
 * workbench 每个页面各占一个 chunk，所以那边只出 `XxxPageLazy`；这里列表页与
 * 360 详情页是**同一份数据层**（`api.ts` / `domain.ts` / `types.ts`）的两个视图，
 * 而「从列表点进某个人」是最高频路径——拆两个 chunk 等于让人每点一次当事人就多
 * 下一次请求。所以两页共用**一次** `import('@/features/party')`（见
 * `app/preload.ts` 的 `PartyListPageLazy` / `PartyDetailPageLazy`），本文件如实
 * 静态导出页面组件，动态入口只留那一处。
 *
 * 代价（与 `material-prep` 桶出口同一取舍）：谁静态引了本域（比如只想要 `PartyLink`
 * 的项目编辑页、案件详情右栏），谁就一并把两页的模块图带进自己的 chunk。这两处都在
 * 懒加载页里（`EditProjectPageLazy` / `ProjectDetailPageLazy`），首屏 chunk 不受影响。
 */

export { PartyListPage } from './components/PartyListPage'
export { PartyDetailPage } from './components/PartyDetailPage'

/**
 * 当事人建档弹窗（顶部「＋ 新建」菜单与当事人库列表页共用）。
 *
 * 消费方是 `components/shared/AppNavbar`，它走的是一次动态 `import('@/features/party')`
 * （与 `app/preload.ts` 的当事人页预载同一个 `import()`）：壳层是首屏 chunk，静态引本域
 * 会把两页模块图钉进首屏。**不要在 AppNavbar 里改成静态 import。**
 */
export { PartyCreateDialog } from './components/PartyCreateDialog'

/**
 * 当事人在业务页里的唯一点击入口（项目编辑页当事人区、案件详情右栏）。
 * 名字带「当事人 360」的虚线链接样式，`id` 缺失时自己退化成纯文本。
 */
export { PartyLink } from './components/PartyLink'

/**
 * 当事人档案字段组（主体类型 / 名称 / 证件 / 电话 / 地址 / 法定代表人），
 * 建档、改档、业务页弹窗共用一份——字段与后端校验规则只在这里维护一遍。
 */
export { PartyFormFields } from './components/PartyFormFields'

/**
 * 小工具页（features/tools）复用的当事人能力：
 * - 检索当事人（身份证合并归档时选人）；
 * - 身份证正反面合并 / 归档（走后端 `identity-docs/merge-id-card` + `bind-merged`）；
 * - 利冲检查 hook（`conflicts/check`，含 OA 登录态失效的 200+unknown 降级）。
 *
 * 只导出函数与类型，不新增第二份端点实现（路径权威仍在 `party/api.ts`）。
 */
export { listParties, mergeIdCardPdf, bindMergedIdentityDoc } from './api'
export { EMPTY_FILTER } from './domain'
export { CONFLICT_VERDICT, usePartyConflict } from './components/use-party-conflict'
export type { ConflictHit, ConflictSide, ConflictVerdict, PartyConflictResult } from './components/use-party-conflict'
export type { IdentityUploadResult, MergeIdCardResult, PartyListItem } from './types'
