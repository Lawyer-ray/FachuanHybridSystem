/**
 * 「交给 Bot」时带过去的第一句：项目名 + 整棵草稿 + 一句「按我说的改」。
 *
 * 写成**可阅读的大纲**而不是 JSON：模型读大纲与人读的是同一份，出问题时律师一眼
 * 就能看出哪儿被理解错了；JSON 一旦字段名漂移，错在哪儿反而看不出来。
 */
import { flattenTree, type PhaseNode } from './special-phase-tree'

export function buildHandoffPrompt(tree: PhaseNode[], title: string): string {
  const flat = flattenTree(tree)
  const lines = flat.map((item) => {
    const d = item.node.deliverables.map((x) => x.name).filter(Boolean)
    const parts = [`${item.no}. ${item.node.name || '未命名阶段'}`]
    if (item.node.acceptance) parts.push(`验收：${item.node.acceptance}`)
    if (d.length > 0) parts.push(`交付物：${d.join('、')}`)
    return parts.join('｜')
  })
  return [
    `【设计阶段】项目：${title || '本项目'}`,
    '当前草稿：',
    lines.length > 0 ? lines.join('\n') : '（还没有阶段）',
    '',
    '请按下面的要求调整，并**给出完整的阶段树**（几步、每步验收标准、每步要交什么）：',
    '（在这里说你的要求，例如「职工安置单独拆一步」「第 3 步再细一点」）',
  ].join('\n')
}
