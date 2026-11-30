/**
 * 证据域的 query key 工厂（口径同 workbenchKeys）。
 *
 * 第一段固定 `'evidence'`：invalidate 时可以按前缀批量命中；后面各段带 caseId /
 * listId，两个案件的清单、两张清单的审计才不会互相顶掉。
 * 每个 key 都 `as const`：key 是数组字面量，不 as const 会被推成 string[]，
 * invalidate 的精确匹配就失去类型约束。
 */
export const evidenceKeys = {
  /** 案件下的全部清单（列表页 + 详情页的清单卡都读它） */
  caseLists: (caseId: number) => ['evidence', 'case-lists', caseId] as const,
  /** 单张清单 + 明细 */
  list: (listId: number) => ['evidence', 'list', listId] as const,
  /** 单张清单的审计结果（与明细分开缓存：审计要现算，明细不用） */
  audit: (listId: number) => ['evidence', 'audit', listId] as const,
}
