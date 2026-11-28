import { casesApi } from './client'

/**
 * 补录 / 修正案件的「前序案件」（血缘）。
 *
 * 为什么需要它：新建下一程序案件时只在**来源唯一**时自动写血缘（见 `nextCaseSource`）。
 * 真实数据里大部分是多条平行程序线（两个被告各走一审+执行、系列案十几个案子），
 * 那种情况页面故意留空——**不猜**。留空之后要能补，否则「多条线」就永远画不回来了。
 *
 * 端点口径（实测）：`PUT /api/v1/cases/cases/{id}`，body 就是 `CaseUpdate` 裸对象
 * （不像合同那样包一层 `{ payload }`）；`previous_case_id: null` 是**真的清空**
 * （后端 `exclude_unset`：不传才是不动）。
 *
 * 会成环/跨委托的请求由后端 400 兜底（`PREVIOUS_CASE_CYCLE` / `PREVIOUS_CASE_OTHER_CONTRACT`），
 * 前端下拉框已经先把这两类候选筛掉了——两道都在，因为下拉框漏一个就会落一条脏血缘。
 */
export async function setPreviousCase(caseId: number, previousCaseId: number | null): Promise<void> {
  await casesApi.put('cases/' + caseId, { json: { previous_case_id: previousCaseId } }).json()
}
