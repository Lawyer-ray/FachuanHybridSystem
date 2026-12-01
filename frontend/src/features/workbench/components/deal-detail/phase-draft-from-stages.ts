/**
 * Bot 给的阶段树（`ui_phase_design_apply` 的参数）→ 前端草稿 `PhaseNode[]`。
 *
 * 模型只知道业务语义（阶段名 / 验收标准 / 交付物），不知道前端的内部字段
 * （`key` / `folders` / `open` / `startDate`）。这层转换就是那条边界：
 *
 * - **每次都给新 key**：草稿是"待保存的东西"，用旧 key 会把上一版草稿的交付物
 *   按 key 接回来（改名场景能对，整树重写场景会把不相干的旧交付物挂上去）。
 * - **层级收敛到 MAX_DEPTH**：清单里让模型最多给两级，但模型不一定听话；超出的
 *   直接拍平丢弃（与 `normalizeTree` 同口径），不让页面渲出一棵表达不了的树。
 * - **交付物一律是计划项**（`planned: true`、无 subpath）：模型说"要交《尽调报告》"
 *   说的是清单，不是磁盘上已经有这份文件。
 */

import { blankPhase, MAX_DEPTH, newDeliverableId, newPhaseKey, type PhaseNode } from './special-phase-tree'

/** 模型侧的阶段节点（与后端 `_PHASE_DESIGN_STAGE` 的字段一一对应） */
export interface DraftStageInput {
  name: string
  acceptance?: string
  deliverables?: string[]
  children?: DraftStageInput[]
}

/** 书名号归一：模型常漏书名号，表里一律带（与"新增交付物"同一个口径） */
function normalizeDocName(raw: string): string {
  const t = raw.trim()
  if (!t) return ''
  return /^《/.test(t) ? t : `《${t.replace(/^《|》$/g, '')}》`
}

export function stagesToDraft(list: readonly DraftStageInput[], depth = 1): PhaseNode[] {
  return list.map((raw) => {
    const node = blankPhase((raw.name ?? '').trim())
    return {
      ...node,
      key: newPhaseKey(),
      acceptance: (raw.acceptance ?? '').trim(),
      folders: depth < MAX_DEPTH && raw.children?.length ? stagesToDraft(raw.children, depth + 1) : [],
      deliverables: (raw.deliverables ?? [])
        .map(normalizeDocName)
        .filter(Boolean)
        .map((name) => ({
          id: newDeliverableId(),
          date: '',
          name,
          version: '',
          state: 'todo' as const,
          planned: true,
        })),
    }
  })
}

/** 参数收窄：`args.stages` 是不是「数组里的对象都至少有 name」。`null` = 形状不对。 */
export function parseDraftStages(input: unknown): DraftStageInput[] | null {
  if (!Array.isArray(input)) return null
  const out: DraftStageInput[] = []
  for (const item of input) {
    if (!item || typeof item !== 'object') return null
    const raw = item as Record<string, unknown>
    if (typeof raw.name !== 'string') return null
    const stage: DraftStageInput = { name: raw.name }
    if (typeof raw.acceptance === 'string') stage.acceptance = raw.acceptance
    if (Array.isArray(raw.deliverables)) {
      stage.deliverables = raw.deliverables.filter((d): d is string => typeof d === 'string')
    }
    if (Array.isArray(raw.children)) {
      const kids = parseDraftStages(raw.children)
      if (kids === null) return null
      stage.children = kids
    }
    out.push(stage)
  }
  return out
}
