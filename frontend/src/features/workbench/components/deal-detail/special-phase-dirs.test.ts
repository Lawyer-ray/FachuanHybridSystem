/**
 * planStageDirs：让磁盘追上阶段树的**计划**（纯函数）。
 *
 * 钉住三件事：
 * - 目录名 = `<编号>-<阶段名>`，子阶段默认与父**平铺**在办案下（律师的 1/2/3 习惯）
 * - 父阶段开了 `nest` 才嵌进父目录（`1-尽职调查/1.1-职工安置文书`）
 * - 节点上的 `dir` 是磁盘事实：只有它和期望路径不一致时才产生 rename，
 *   删掉中间一步（编号回收）也只会改后面的那几个
 */
import { describe, expect, it } from 'vitest'

import type { PhaseNode } from './special-phase-tree'
import { countOps, leafOf, parentDirOf, planStageDirs, safeDirName } from './special-phase-dirs'

function node(name: string, over: Partial<PhaseNode> = {}): PhaseNode {
  return {
    key: over.key ?? name,
    name,
    acceptance: '',
    open: false,
    startDate: '',
    folders: [],
    deliverables: [],
    ...over,
  }
}

const CASE = '3-办案'

describe('目录名与路径', () => {
  it('安全目录名：路径分隔符等非法字符换成连字符，空名兜底', () => {
    expect(safeDirName('尽职/调查')).toBe('尽职-调查')
    expect(safeDirName('  a  b  ')).toBe('a b')
    expect(safeDirName('   ')).toBe('未命名阶段')
  })

  it('父级 / 末段', () => {
    expect(parentDirOf('3-办案/1-尽调')).toBe('3-办案')
    expect(parentDirOf('1-尽调')).toBe('')
    expect(leafOf('3-办案/1-尽调')).toBe('1-尽调')
  })
})

describe('新建：整棵树都还没落盘', () => {
  it('平铺（默认）：子阶段与父阶段同层，编号带点', () => {
    const tree = [node('尽调', { key: 'a' }), node('方案设计', { key: 'b', folders: [node('职工安置文书', { key: 'b1' })] })]
    const plan = planStageDirs(tree, CASE)
    expect([...plan.dirs.values()]).toEqual([
      '3-办案/1-尽调',
      '3-办案/2-方案设计',
      '3-办案/2.1-职工安置文书',
    ])
    expect(plan.ops.map((o) => o.kind)).toEqual(['mkdir', 'mkdir', 'mkdir'])
    expect(countOps(plan)).toEqual({ mkdir: 3, rename: 0, manual: 0 })
  })

  it('嵌套：父阶段开了 nest，子阶段落进父目录里', () => {
    const tree = [node('尽调', { key: 'a', nest: true, folders: [node('职工安置文书', { key: 'a1' })] })]
    const plan = planStageDirs(tree, CASE)
    expect(plan.dirs.get('a1')).toBe('3-办案/1-尽调/1.1-职工安置文书')
    // 先父后子：父目录必须先建出来，子目录才落得进去
    expect(plan.ops.map((o) => o.to)).toEqual(['3-办案/1-尽调', '3-办案/1-尽调/1.1-职工安置文书'])
  })

  it('没有阶段根（还没认到「办案」）时不带前缀，由调用方决定是否真的落盘', () => {
    const plan = planStageDirs([node('尽调', { key: 'a' })], null)
    expect(plan.dirs.get('a')).toBe('1-尽调')
  })
})

describe('改名 / 编号回收：只在 dir 与期望路径不一致时动磁盘', () => {
  it('已落盘且一致 → 无动作（重复保存不会重复发请求）', () => {
    const tree = [node('尽调', { key: 'a', dir: '3-办案/1-尽调' })]
    expect(planStageDirs(tree, CASE).ops).toEqual([])
  })

  it('改名 → 同层 rename（从旧目录搬到新目录）', () => {
    const tree = [node('尽职调查', { key: 'a', dir: '3-办案/1-尽调' })]
    expect(planStageDirs(tree, CASE).ops).toEqual([
      { kind: 'rename', key: 'a', name: '尽职调查', from: '3-办案/1-尽调', to: '3-办案/1-尽职调查' },
    ])
  })

  it('删掉中间一步 → 后面的编号回收，只改被影响的那些', () => {
    // 原 1-尽调 / 2-方案设计 / 3-文件起草，删掉 2 → 3 变成 2
    const tree = [
      node('尽调', { key: 'a', dir: '3-办案/1-尽调' }),
      node('文件起草', { key: 'c', dir: '3-办案/3-文件起草' }),
    ]
    const plan = planStageDirs(tree, CASE)
    expect(plan.ops).toEqual([
      { kind: 'rename', key: 'c', name: '文件起草', from: '3-办案/3-文件起草', to: '3-办案/2-文件起草' },
    ])
    expect(plan.dirs.get('c')).toBe('3-办案/2-文件起草')
  })

  it('父阶段改名 → 整棵子树跟着搬，子阶段不再单独产生 rename', () => {
    const tree = [
      node('尽调', {
        key: 'a',
        dir: '3-办案/1-调查',
        nest: true,
        folders: [node('职工安置文书', { key: 'a1', dir: '3-办案/1-调查/1.1-职工安置文书' })],
      }),
    ]
    const plan = planStageDirs(tree, CASE)
    expect(plan.ops).toEqual([
      { kind: 'rename', key: 'a', name: '尽调', from: '3-办案/1-调查', to: '3-办案/1-尽调' },
    ])
    expect(plan.dirs.get('a1')).toBe('3-办案/1-尽调/1.1-职工安置文书')
  })
})

describe('做不到的动作要显式标出来', () => {
  it('平铺 ↔ 嵌套切换 = 跨父目录，标 manual 而不是假装能 rename', () => {
    const tree = [
      node('尽调', { key: 'a', dir: '3-办案/1-尽调', nest: true, folders: [node('职工安置', { key: 'a1', dir: '3-办案/1.1-职工安置' })] }),
    ]
    const plan = planStageDirs(tree, CASE)
    expect(plan.ops).toEqual([
      {
        kind: 'manual',
        key: 'a1',
        name: '职工安置',
        from: '3-办案/1.1-职工安置',
        to: '3-办案/1-尽调/1.1-职工安置',
      },
    ])
  })
})
