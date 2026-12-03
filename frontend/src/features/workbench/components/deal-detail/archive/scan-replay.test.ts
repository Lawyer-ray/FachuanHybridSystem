/**
 * 演示「扫描导入」的派生逻辑（纯函数，node 环境）。
 *
 * 钉两件事：
 * ① **归位结果只由页号派生**（`scanFiledAt`），不另存状态——暂停/跳过/重播都只动页号，
 *    一旦这里开始「记住已归位」，就会出现「计数走完但清单没长」的分叉；
 * ② 重复页 / 无文本页**什么都不归位**：脚本第 7、9 页正是「人只复核两条」那句话的落点，
 *    回归成「每页都归位」会让演示里那句台词变假。
 */
import { describe, expect, it } from 'vitest'

import { EMPTY_SCAN_FILED, SCAN_PAGES, scanFiledAt, toScanFileName } from './scan-replay'

describe('toScanFileName', () => {
  it('扫描件统一补「（扫描件）.pdf」，不在 UI 里另编扩展名', () => {
    expect(toScanFileName('委托代理合同')).toBe('委托代理合同（扫描件）.pdf')
  })
})

describe('scanFiledAt', () => {
  it('一页没推 → 空结果（且复用同一份常量，下游 memo 不会失效）', () => {
    const state = scanFiledAt(0)
    expect(state.byItemNo.size).toBe(0)
    expect(EMPTY_SCAN_FILED.byItemNo.size).toBe(0)
  })

  it('推到第 1 页只归位第 4 项（委托合同）', () => {
    const { byItemNo } = scanFiledAt(1)
    expect([...byItemNo.keys()]).toEqual([4])
    expect(byItemNo.get(4)).toEqual(['委托代理合同（扫描件）.pdf'])
  })

  it('同一项被多页命中时文件按页序追加（第 4 项 = 委托合同 + 风险告知书）', () => {
    const { byItemNo } = scanFiledAt(3)
    expect(byItemNo.get(4)).toEqual(['委托代理合同（扫描件）.pdf', '风险告知书（扫描件）.pdf'])
  })

  it('重复页（第 7 页）与无文本页（第 9 页）不归位任何项', () => {
    const at7 = scanFiledAt(7)
    const at8 = scanFiledAt(8)
    const at9 = scanFiledAt(9)
    // 第 7 页前后：归位项数不变
    expect([...at7.byItemNo.keys()]).toEqual([...scanFiledAt(6).byItemNo.keys()])
    // 第 9 页（无文本）也不产生新项
    expect([...at9.byItemNo.keys()]).toEqual([...at8.byItemNo.keys()])
  })

  it('推到结尾把所有「已归位」页都覆盖到（项号集合与文件总数都对得上）', () => {
    const filed = SCAN_PAGES.filter((page) => page.kind === 'filed') as { itemNo: number; doc: string }[]
    const { byItemNo } = scanFiledAt(SCAN_PAGES.length)
    expect(new Set(byItemNo.keys())).toEqual(new Set(filed.map((page) => page.itemNo)))
    const files = [...byItemNo.values()].flat()
    expect(files).toHaveLength(filed.length)
    expect(files).toContain(toScanFileName('办案质量监督卡'))
  })

  it('推到超出脚本长度也不抛错（重播时页号可能先到结尾再多一步）', () => {
    expect(() => scanFiledAt(SCAN_PAGES.length + 3)).not.toThrow()
  })
})
