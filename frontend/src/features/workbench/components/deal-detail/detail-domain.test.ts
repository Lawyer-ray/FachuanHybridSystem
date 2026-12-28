/**
 * 争议解决详情页派生数据的**出口面**（`detail-domain.ts` 是个纯 barrel）。
 *
 * 为什么值得测：这个文件里没有算法，它是 20+ 个组件唯一的 import 路径，风险全在
 * 「接线」上。文件头写明刻意逐个列出 re-export 而**不用 `export *`**（`export *`
 * 会把内部符号悄悄变成对外 API）。所以这里钉三件事：
 *
 * 1. 出口面就是注释里那一串，不多不少（真有人改成 `export *`，键集立刻对不上）；
 * 2. 每个名字都是**它所声明的那个域模块里的同一个函数**——不是抄一份、也不是指错
 *    模块（指错不会报错，只会在某天口径分叉时才暴露）；
 * 3. 本 PR 新加的 `canDrawTermBar` / `contractTermFilled` 必须能从 barrel 走通：
 *    页顶周期轴（`NonLitTermBar`）与卡内进度条（`AdvisorTermCard`）共用这一份判据，
 *    一旦有人各写一遍 `!from || !to`，顾问页就会同时出现两条服务期横条。
 */
import { describe, expect, it } from 'vitest'

import * as barrel from './detail-domain'
import * as caseSection from './detail/case-section-domain'
import * as chain from './detail/chain-domain'
import * as filename from './detail/filename-text'
import * as header from './detail/header-domain'
import * as rail from './detail/rail-domain'
import * as term from './detail/term-domain'

type ModuleExports = Record<string, unknown>

/** barrel 里每个**运行时**导出（类型导出没有运行时痕迹，不在此列）各自来自哪个模块 */
const GROUPS: Array<{ name: string; module: ModuleExports; exports: string[] }> = [
  {
    name: 'chain-domain',
    module: chain,
    exports: [
      'STAGE_ORDER',
      'ambiguousStages',
      'branchLabel',
      'buildStagePlan',
      'caseBranches',
      'caseLinesLabel',
      'chainShape',
      'chainSteps',
      'chainSummary',
      'lineName',
      'nextCaseSource',
      'nextStage',
      'orderChain',
      'planCases',
      'trimPlan',
      'wouldCycle',
    ],
  },
  {
    name: 'case-section-domain',
    module: caseSection,
    exports: [
      'CASE_SECTION_VIEW_KEY_PREFIX',
      'caseMetaParts',
      'caseSectionViewKey',
      'legalStatusGroups',
      'parseCaseSectionView',
      'readCaseSectionView',
      'timelineEntries',
      'writeCaseSectionView',
    ],
  },
  {
    name: 'rail-domain',
    module: rail,
    exports: [
      'buildDeadlines',
      'contactGroups',
      'dueDays',
      'dueLabel',
      'dueTone',
      'dueToneLabel',
      'feeStats',
      'moneyRows',
      'nearestDeadline',
      'railFacts',
      'railParties',
    ],
  },
  { name: 'term-domain', module: term, exports: ['canDrawTermBar', 'contractTermFilled'] },
  {
    name: 'header-domain',
    module: header,
    exports: ['crumbName', 'deadlineChipClasses', 'deadlineChipView', 'headerMetaParts'],
  },
  { name: 'filename-text', module: filename, exports: ['shortDocName', 'splitLinkText', 'stripEntryParens'] },
]

const expectedNames = GROUPS.flatMap((g) => g.exports)

describe('detail-domain：出口面', () => {
  it('运行时导出的名字集合与逐个列出的清单一致（没有 export * 把内部符号摊出来）', () => {
    expect(Object.keys(barrel).sort()).toEqual([...expectedNames].sort())
  })

  it('每个名字都指向它声明的那个域模块里的同一份实现', () => {
    const values = barrel as unknown as ModuleExports
    const mismatched = GROUPS.flatMap((g) =>
      g.exports
        .filter((name) => values[name] === undefined || values[name] !== g.module[name])
        .map((name) => `${g.name}.${name}`),
    )
    expect(mismatched).toEqual([])
  })
})

describe('detail-domain：服务期判据（页顶轴与卡内进度条共用的那一份）', () => {
  it('起止日两端齐全才算画得出周期轴', () => {
    expect(barrel.canDrawTermBar('2026-01-01', '2026-12-31')).toBe(true)
    expect(barrel.canDrawTermBar('2026-01-01', '')).toBe(false)
    expect(barrel.canDrawTermBar('', '2026-12-31')).toBe(false)
  })

  it('合同字段判据只看 from / to，不拿名称推断兜底', () => {
    expect(barrel.contractTermFilled({ from: '2026-01-01', to: '2026-12-31' })).toBe(true)
    expect(barrel.contractTermFilled({ from: '2026-01-01', to: '' })).toBe(false)
  })
})
