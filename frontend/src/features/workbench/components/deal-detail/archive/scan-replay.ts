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
 * 12 页脚本。项号 = 诉讼归档清单的**展示序号**（非精简视图）：
 * 4 委托合同、风险告知书 / 5 授权委托证明材料 / 6 收费凭证 / 8 起诉书 /
 * 9 阅卷笔录 / 11 调查材料等案件关联材料 / 17 庭审笔录 / 18 判决书、调解书 / 19 监督卡。
 * 第 7 页重复、第 9 页无文本层——这两页什么都不归位，是「人只复核两条」那句话的落点。
 *
 * 同一个项会被多页命中（第 1、3 页都归到第 4 项）——那正是「委托合同、风险告知书」一项两份材料。
 */
export const SCAN_PAGES: readonly ScanPage[] = [
  { page: 1, kind: 'filed', doc: '委托代理合同', itemNo: 4 },
  { page: 2, kind: 'filed', doc: '授权委托书', itemNo: 5 },
  { page: 3, kind: 'filed', doc: '风险告知书', itemNo: 4 },
  { page: 4, kind: 'filed', doc: '民事起诉状', itemNo: 8 },
  { page: 5, kind: 'filed', doc: '证据目录', itemNo: 11 },
  { page: 6, kind: 'filed', doc: '律师费电子发票', itemNo: 6 },
  { page: 7, kind: 'duplicate' },
  { page: 8, kind: 'filed', doc: '阅卷笔录', itemNo: 9 },
  { page: 9, kind: 'noText' },
  { page: 10, kind: 'filed', doc: '庭审笔录', itemNo: 17 },
  { page: 11, kind: 'filed', doc: '民事调解书', itemNo: 18 },
  { page: 12, kind: 'filed', doc: '办案质量监督卡', itemNo: 19 },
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
