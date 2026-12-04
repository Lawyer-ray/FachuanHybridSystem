/**
 * 「查企业」/ 现场建档在工作台桶出口里的再出口。
 *
 * 实现已下沉到 `lib/enterprise-lookup.ts`：当事人库的建档弹窗（`features/party`）现在也要
 * 这条链路，留在工作台里就会逼另一个域跨域深引，或者各抄一份超时与数据源默认值——
 * 同一个「新建当事人」在两个入口里能做不一样的事，正是这么来的。
 *
 * 保留同名再出口只为不搬动既有引用：`api/party.ts` 的 `from './client-enterprise'`、
 * `NewProjectDialogContainer`（含它的两个 dom 测试里 `vi.mock('../../api/client-enterprise')`）。
 */
export * from '@/lib/enterprise-lookup'
