/**
 * 当事人列表的表格规则常量：每页条数白名单、排序档与「再点一次去哪」。
 *
 * 单独一个 `.ts`（不含组件）而不是塞进 `SortableTh.tsx` / `PartyPagination.tsx`：
 * react-refresh 只允许组件文件导出组件，混着导出常量会让热更新退化（eslint 直接报错）。
 */

import type { PartyListSort } from '../../types'

/**
 * 每页条数选项：与 `domain.ts` 里 `filterFromSearch` 的白名单是同一套。
 * 那边没导出常量，地址栏里给了别的值会被回落成默认 50——所以这里不能出现第 4 个选项，
 * 否则它就是一个「选了不生效」的死选项。
 */
export const PAGE_SIZE_OPTIONS = [20, 50, 100] as const

export type SortColumn = 'name' | 'cases' | 'updated'

/**
 * 可排序表头的当前态与「再点一次」的去向。
 *
 * 排序白名单（`PartyListSort`）只有 `name_asc` / `case_desc` / `updated_desc` /
 * `updated_asc` 四个值：姓名与案件数**没有反向值**（后端也不认 `name_desc` /
 * `case_asc`），所以这两列第二次点击回到默认序（最近更新在前），
 * 而不是在界面上假装能排一个后端不存在的方向。
 */
export function sortState(
  column: SortColumn,
  sort: PartyListSort,
): { ariaSort: 'ascending' | 'descending' | 'none'; next: PartyListSort; title: string } {
  if (column === 'updated') {
    if (sort === 'updated_desc') {
      return { ariaSort: 'descending', next: 'updated_asc', title: '再点一次按最早更新排序' }
    }
    if (sort === 'updated_asc') {
      return { ariaSort: 'ascending', next: 'updated_desc', title: '再点一次按最近更新排序' }
    }
    return { ariaSort: 'none', next: 'updated_desc', title: '按最近更新排序' }
  }

  const active = column === 'name' ? sort === 'name_asc' : sort === 'case_desc'
  if (active) {
    return {
      ariaSort: column === 'name' ? 'ascending' : 'descending',
      next: 'updated_desc',
      title: '再点一次恢复默认排序（最近更新）',
    }
  }
  return column === 'name'
    ? { ariaSort: 'none', next: 'name_asc', title: '按姓名排序' }
    : { ariaSort: 'none', next: 'case_desc', title: '按案件数排序（含已结案）' }
}
