/**
 * 演示「扫描导入」的脚本与纯函数。**没有 React**，所以视图（`DemoScanReplay`）、
 * 清单（`ArchiveChecklistPanel`）和测试都能直接引用同一份数据，派生规则只有一处。
 *
 * 为什么从视图文件里拆出来：`DemoScanReplay` 只要多导出一个函数就撞
 * `react-refresh/only-export-components`（组件文件只能导出组件）；而脚本本身
 * ——页数、类别、落到清单第几项——是**数据**，跟「怎么画那一行计数」不是一件事。
 */

type ScanPage =
  | { page: number; kind: 'filed'; doc: string; itemNo: number }
  | { page: number; kind: 'duplicate' }
  | { page: number; kind: 'noText' }

/**
 * 12 页脚本。项号 = 诉讼归档清单的**展示序号**（非精简视图）。
 *
 * ⚠️ **只往「空项」归位**（2026-12-04 用户实指「归档工作台为什么会有重复文件」）：
 * 原先第 1/3/4/5/6/8/10/11/12 页都往**已有正本**的项里塞一份「xxx（扫描件）.pdf」，
 * 于是同一份文书在清单里出现两行（合同正本 + 扫描件、发票 + 扫描件…），看着就像系统重复归档。
 * 现在的脚本只补真正缺的格子：10 会见当事人谈话笔录 / 13 承办律师代理意见 / 14 集体讨论记录。
 * 其余页是**重复件**与**无文本层**——这恰好是「机器先替人筛一遍」那句话的落点：
 * 12 页里只有 3 页是新文书，其余 9 页要么已经在卷、要么读不出字，所以人只需复核那两条。
 */
export const SCAN_PAGES: readonly ScanPage[] = [
  { page: 1, kind: 'filed', doc: '会见当事人谈话笔录', itemNo: 10 },
  { page: 2, kind: 'duplicate' },
  { page: 3, kind: 'filed', doc: '承办律师代理意见', itemNo: 13 },
  { page: 4, kind: 'noText' },
  { page: 5, kind: 'filed', doc: '集体讨论记录', itemNo: 14 },
  { page: 6, kind: 'duplicate' },
  { page: 7, kind: 'duplicate' },
  { page: 8, kind: 'noText' },
  { page: 9, kind: 'duplicate' },
  { page: 10, kind: 'duplicate' },
  { page: 11, kind: 'duplicate' },
  { page: 12, kind: 'duplicate' },
]

/** 归位后材料行的文件名：扫描件都是扫描 PDF，别在 UI 里编别的扩展名 */
export function toScanFileName(doc: string): string {
  return `${doc}（扫描件）.pdf`
}

/** 一次回放已经产出的「归位」结果：清单展示序号（1 基）→ 该页归进去的文件 */
export interface ScanFiledState {
  byItemNo: ReadonlyMap<number, readonly string[]>
}

/** 空结果（重播 / 未开始 / 非演示路径）。常量化，免得每次渲染一个新 Map 触发下游 memo 失效 */
export const EMPTY_SCAN_FILED: ScanFiledState = { byItemNo: new Map() }

/**
 * 由「已经推到第几页」派生归位结果。**不另存状态**：暂停/跳过/重播都只动页号，
 * 派生值自然跟着对，不会出现「计数走完了但清单没长」的分叉。
 */
export function scanFiledAt(revealed: number): ScanFiledState {
  const byItemNo = new Map<number, string[]>()
  for (const page of SCAN_PAGES.slice(0, revealed)) {
    if (page.kind !== 'filed') continue
    const list = byItemNo.get(page.itemNo) ?? []
    list.push(toScanFileName(page.doc))
    byItemNo.set(page.itemNo, list)
  }
  return { byItemNo }
}
