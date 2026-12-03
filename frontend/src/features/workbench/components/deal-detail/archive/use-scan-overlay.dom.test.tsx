// @vitest-environment jsdom
/**
 * `useScanOverlay`：演示回放的「扫描归位」叠加到清单上的那一层显示完成度。
 *
 * 全绿的界面 + 错的 n/m 是这一层最容易犯的错，所以每条断言都锁一条注释里写死的约定：
 * ① **按 code 查、不按展示序号**——精简视图/重排会让「第 3 项」不再是同一项，
 *    按序号回填会把别的项的页数挂到这一行上；
 * ② **只把非模板项算进完成数**——模板项永远「已完成」，算进去会让进度算爆；
 * ③ **`donePercent` 封顶 100**——演出补齐后 done 可能大于 total（后端 total 只算非模板项）；
 * ④ **map 里的页号越界不许炸**——回放用的页号来自 PDF 页码，清单项数改了就可能越界。
 */
import { renderHook } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import type { ArchiveChecklist, ArchiveChecklistItem } from '../../../api'

import { useScanOverlay } from './use-scan-overlay'

function item(over: Partial<ArchiveChecklistItem> & { code: string }): ArchiveChecklistItem {
  return {
    name: over.code,
    template: null,
    required: true,
    auto_detect: null,
    source: 'manual',
    completed: false,
    material_ids: [],
    materials: [],
    has_case_material: false,
    ...over,
  }
}

/** 非诉 4 项：1 项已完成、2 项必填待补、1 项模板（永远「已完成」的那类） */
const CHECKLIST: ArchiveChecklist = {
  archive_category: 'nonlitigation',
  archive_category_label: '非诉',
  compact_archive: false,
  items: [
    item({ code: 'contract_original', completed: true, required: true }),
    item({ code: 'judgment', required: true }),
    item({ code: 'archive_document', template: 'archive_doc', required: false }),
    item({ code: 'case_summary', required: false }),
  ],
  // 与后端同口径：只算非模板项（contract_original / judgment / case_summary 三项）
  completed_count: 1,
  total_count: 3,
  required_completed_count: 1,
  required_total_count: 2,
  completion_percentage: 33.3,
}

const overlay = (
  data: ArchiveChecklist | undefined,
  scanFiledByItemNo: ReadonlyMap<number, readonly string[]> | null,
) => renderHook(() => useScanOverlay(data, scanFiledByItemNo)).result.current

const NONE: ReadonlyMap<number, readonly string[]> | null = null

describe('没有回放时：显示的就是服务端那份清单', () => {
  it('完成度直接照抄后端，isDone 只认 completed', () => {
    const r = overlay(CHECKLIST, NONE)
    expect(r.doneCount).toBe(1)
    expect(r.totalCount).toBe(3)
    expect(r.requiredDoneCount).toBe(1)
    expect(Math.round(r.donePercent)).toBe(33)
    expect(r.isDone(CHECKLIST.items[0]!)).toBe(true)
    expect(r.isDone(CHECKLIST.items[1]!)).toBe(false)
  })

  it('没有归位页时返回**同一个**空数组（每渲染造新数组会让下游 useMemo/依赖全失效）', () => {
    const r = overlay(CHECKLIST, NONE)
    const a = r.scanDocsOf(CHECKLIST.items[1]!)
    const b = r.scanDocsOf(CHECKLIST.items[3]!)
    expect(a).toEqual([])
    expect(a).toBe(b)
  })

  it('清单还没拉到（undefined）时全部归零，不是 NaN', () => {
    const r = overlay(undefined, new Map([[1, ['第1页']]]))
    expect(r.totalCount).toBe(0)
    expect(r.doneCount).toBe(0)
    expect(r.requiredDoneCount).toBe(0)
    expect(r.donePercent).toBe(0)
    expect(r.scanDocsOf(CHECKLIST.items[1]!)).toEqual([])
  })
})

describe('回放归位后：页数长在清单行上，完成数按后端口径叠', () => {
  it('归位到未完成的非模板项 → 行变绿、done/total 上涨、必填完成数也上涨', () => {
    // 回放第 2 页归到「第 2 项（judgment）」——回放给的是清单项**序号**，从 1 起
    const r = overlay(CHECKLIST, new Map([[2, ['第2页 民事判决书', '第3页']]]))
    expect(r.scanDocsOf(CHECKLIST.items[1]!)).toEqual(['第2页 民事判决书', '第3页'])
    expect(r.isDone(CHECKLIST.items[1]!)).toBe(true)
    expect(r.doneCount).toBe(2)
    expect(r.requiredDoneCount).toBe(2)
    expect(Math.round(r.donePercent)).toBe(67)
  })

  it('归位到非必填的非模板项 → 完成数涨、必填完成数不涨', () => {
    const r = overlay(CHECKLIST, new Map([[4, ['第9页 结案说明']]]))
    expect(r.doneCount).toBe(2)
    expect(r.requiredDoneCount).toBe(1)
  })

  // 模板项在清单里永远「已完成」，后端 completed_count 也不数它们。如果把归位到模板项的
  // 页数算进 extraDone，进度会凭空空涨一格。但**行的页数要显示**（演示里那几页确实进去了）。
  it('归位到模板项 → 页数照显示，但不算进完成数', () => {
    const r = overlay(CHECKLIST, new Map([[3, ['第5页 授权委托书']]]))
    expect(r.scanDocsOf(CHECKLIST.items[2]!)).toEqual(['第5页 授权委托书'])
    expect(r.isDone(CHECKLIST.items[2]!)).toBe(true)
    expect(r.doneCount).toBe(1)
    expect(r.requiredDoneCount).toBe(1)
  })

  it('查的是 code：同一个 code 的另一个对象也查得到，换了 code 就查不到', () => {
    const r = overlay(CHECKLIST, new Map([[2, ['第2页']]]))
    expect(r.scanDocsOf({ ...CHECKLIST.items[1]! })).toEqual(['第2页'])
    expect(r.scanDocsOf({ ...CHECKLIST.items[1]!, code: 'someone_else' })).toEqual([])
  })

  it('页号越界（清单项数被精简/改过）不报错、也不挂到任何一行上', () => {
    const r = overlay(CHECKLIST, new Map([[99, ['第1页']]]))
    expect(r.doneCount).toBe(1)
    expect(r.requiredDoneCount).toBe(1)
    expect(r.scanDocsOf(CHECKLIST.items[0]!)).toEqual([])
  })
})

describe('donePercent 的口径', () => {
  it('演出的补齐项让 done 超过 total 时封顶 100（不出现 133%）', () => {
    const full: ArchiveChecklist = { ...CHECKLIST, completed_count: 3, required_completed_count: 2 }
    const r = overlay(full, new Map([[2, ['第2页']]]))
    expect(r.doneCount).toBe(4)
    expect(r.totalCount).toBe(3)
    expect(r.donePercent).toBe(100)
  })
})
