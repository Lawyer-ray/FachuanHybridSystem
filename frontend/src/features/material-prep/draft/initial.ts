import type { BundleMat, DraftState, PageKey, Segment } from '../types'
import { nextSegId } from './seg-id'

/**
 * 草稿形状的 schema 版本。
 *
 * v1 = 没有本键的存量草稿；v2 = 经 `migrateDraft` / `buildInitialDraft` 归一后的形状
 * （段 id 已补齐、单值 `pageQuality` 已收进按源的新形状）。
 *
 * 升版判据是「读路径是否必须做一次性归一」，不是「有没有新增字段」——新增可选字段
 * 旧前端忽略即可，加版本号反而会让一份能读的草稿被误判成需要迁移。
 */
export const DRAFT_SCHEMA_VERSION = 2

/** 给草稿盖上当前 schema 版本；已是当前版本返回原引用（调用方不必自己判空）。 */
export function withSchemaVersion(d: DraftState): DraftState {
  if (d.schemaVersion === DRAFT_SCHEMA_VERSION) return d
  return { ...d, schemaVersion: DRAFT_SCHEMA_VERSION }
}

/**
 * 初始草稿里**不含副作用**的那一段：每个源素材默认一整段，覆盖其全部页。
 *
 * 为什么单独成文件：这段逻辑的两个消费方是 `resolve.buildInitialDraft`（读附件
 * 字节算页数，所以本目录唯一含副作用的就是 resolve）与 `segments.resetSegments`
 * （纯不可变运算）。留在 resolve 里会让纯运算层反向依赖含副作用层——`segments`
 * 只要一份「每源一段」的初始化，却被迫把 `../api` 与 pdf.js 一起拉进模块图。
 */
export function initialSegments(mats: BundleMat[]): Segment[] {
  return mats.map((m, mi) => {
    const refs: PageKey[] = []
    for (let p = 1; p <= m.pages; p++) refs.push({ mi, p })
    return { id: nextSegId(), t: '', fn: m.n, refs, manual: false }
  })
}
