// @vitest-environment jsdom
/**
 * PhaseListCard：「阶段与交付物」卡（读数条 + 三个创建动作 + 真表格 + 脚注）。
 *
 * 读数条是 2026-12 从独立一张「阶段进度」卡并过来的（那张卡下半截又把同一棵
 * 阶段树列了一遍，与下面的 PhaseTable 逐行重复）。口径本身在
 * `special-phase-tally.test.ts`，这里只钉「何时画 / 画在哪 / 与表同源」。
 *
 * 薄编排层，但两条落库口径必须守住：
 * - **折叠/展开** 是纯 UI 位置 → 走 `onTreeChange`（本地即时生效）
 * - **改名** 是业务数据 → 走 `onSave`（必须提交后端）
 * 三个按钮也只是创建，没有任何导航型按钮（项目红线）。
 */
import { fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }))

import { toast } from 'sonner'

import { PhaseListCard } from './PhaseListCard'
import type { PhaseNode } from './special-phase-tree'

function node(over: Partial<PhaseNode> = {}): PhaseNode {
  return { key: 'ph_1', name: '尽职调查', acceptance: '', open: false, startDate: '', folders: [], deliverables: [], ...over }
}

const TREE: PhaseNode[] = [
  node({
    key: 'a',
    name: '尽职调查',
    state: 'done',
    deliverables: [{ id: 'd1', date: '2026-10-03', name: '《尽调报告》', version: 'v2', state: 'ok', subpath: 'p/a.pdf', planned: false }],
  }),
]

/* 两个阶段一交付物：表格行与读数条必须读出同一批数 */
const TWO_PHASES: PhaseNode[] = [
  TREE[0]!,
  node({
    key: 'b',
    name: '方案设计',
    state: 'doing',
    deliverables: [{ id: 'd2', date: '', name: '《方案稿》', version: '', state: 'todo', subpath: undefined, planned: true }],
  }),
]

function setup(over: Partial<Parameters<typeof PhaseListCard>[0]> = {}) {
  const handlers = {
    saving: false,
    isLoading: false,
    endpointNote: null,
    fileCountOf: vi.fn(() => 0),
    onTreeChange: vi.fn(),
    onSave: vi.fn(),
    onOpenDeliverable: vi.fn(),
    onDraftInto: vi.fn(),
    /* 阶段根：默认已认到「办案」，与真实非诉项目一致 */
    stageRoot: '3-办案' as string | null,
    stageRootCandidates: [
      { name: '1-律师资料', subpath: '1-律师资料' },
      { name: '3-办案', subpath: '3-办案' },
    ],
    onChangeStageRoot: vi.fn(),
    ...over,
  }
  const view = render(<PhaseListCard tree={TREE} {...handlers} />)
  return { ...handlers, ...view }
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('卡片头', () => {
  it('标题与操作提示', () => {
    setup()
    expect(screen.getByText('阶段与交付物')).toBeTruthy()
    expect(screen.getByText('双击改名 · 目录名即文件夹名')).toBeTruthy()
  })

  it('阶段根下拉：默认选「办案」，候选来自根层目录，选了就上报', () => {
    const { onChangeStageRoot } = setup()
    const select = screen.getByLabelText('阶段所在目录') as HTMLSelectElement
    expect(select.value).toBe('3-办案')
    expect(within(select).getByText('自动（找「办案」目录）')).toBeTruthy()
    expect(within(select).getByText('1-律师资料')).toBeTruthy()
    fireEvent.change(select, { target: { value: '1-律师资料' } })
    expect(onChangeStageRoot).toHaveBeenCalledWith('1-律师资料')
    // 选回「自动」= null（hook 里回落到自动识别）
    fireEvent.change(select, { target: { value: '' } })
    expect(onChangeStageRoot).toHaveBeenLastCalledWith(null)
  })

  it('读数条就在表头上：5 个数字全部由同一棵阶段树数出', () => {
    setup({ tree: TWO_PHASES })
    // 限定在读数条里找：「进行中 / 已完成」在下方的表格状态列里也有同名字样
    const strip = screen.getByText('阶段完成度').parentElement!.parentElement!
    for (const label of ['阶段', '已完成', '进行中', '交付物']) {
      expect(within(strip).getByText(label)).toBeTruthy()
    }
    expect(within(strip).getByText('2')).toBeTruthy() // 阶段
    expect(within(strip).getByText('50%')).toBeTruthy() // 完成度 = 已完成阶段 / 阶段 = 1/2
    // 交付物 1/2：已落盘的 1 份算 delivered，计划项算总数但不算已交付
    expect(within(strip).getByText('1/2')).toBeTruthy()
    // 与表格同源：表里也是这 2 行
    expect(document.querySelectorAll('tr[data-phase-row]')).toHaveLength(2)
  })

  it('空树 / 读取中都不画读数条（不拿 0% 冒充「还没设计阶段」）', () => {
    setup({ tree: [] })
    expect(screen.queryByText('阶段完成度')).toBeNull()
    expect(screen.queryByText('0%')).toBeNull()
    setup({ tree: [], isLoading: true })
    expect(screen.queryByText('阶段完成度')).toBeNull()
  })

  it('三个按钮都是创建动作（没有导航按钮）', () => {
    setup()
    expect(screen.getByRole('button', { name: /设计阶段/ })).toBeTruthy()
    expect(screen.getByRole('button', { name: /从 0 起草/ })).toBeTruthy()
    expect(screen.getByRole('button', { name: /新增交付物/ })).toBeTruthy()
  })
})

describe('端点不可用提示', () => {
  it('有 endpointNote 时提示「只保存在本页」', () => {
    setup({ endpointNote: '404' })
    expect(screen.getByText(/合同阶段接口暂不可用（404）：阶段改动只保存在本页/)).toBeTruthy()
  })

  it('无 endpointNote 时不渲染提示块', () => {
    setup()
    expect(screen.queryByText(/合同阶段接口暂不可用/)).toBeNull()
  })
})

describe('空态', () => {
  it('读取中提示', () => {
    setup({ tree: [], isLoading: true })
    expect(screen.getByText('正在读取阶段…')).toBeTruthy()
  })

  it('无阶段且不读取中时引导起手方式（并说明目录会自动建在阶段根下）', () => {
    setup({ tree: [] })
    expect(screen.getByText(/这份专项还没有阶段/)).toBeTruthy()
    // 文案要说清建在哪一层，否则律师会去合同根下建（那只会多出两个"阶段"）
    expect(screen.getByText(/自动在「3-办案」下按「序号-阶段名」建好各自的目录/)).toBeTruthy()
  })

  it('有阶段目录读不到 → 显式提示，不画成「还没交东西」', () => {
    setup({ tree: TWO_PHASES, dirErrors: ['3-办案/9-临时', '3-办案/8-废弃'] })
    expect(screen.getByText(/2 个阶段目录读不到/)).toBeTruthy()
    expect(screen.getByText(/3-办案\/9-临时/)).toBeTruthy()
  })

  it('认不出「办案」目录时不猜阶段，改为让律师指定', () => {
    setup({ tree: [], stageRoot: null })
    expect(screen.getByText(/没找到「办案」目录/)).toBeTruthy()
    expect(screen.queryByText(/这份专项还没有阶段/)).toBeNull()
  })
})

describe('表格动作：折叠走本地、改名走落库', () => {
  it('点行（非名字区）→ onTreeChange 收到翻转后的树', () => {
    const { onTreeChange, onSave } = setup()
    fireEvent.click(document.querySelector('tr[data-phase-row] td')!)
    expect(onTreeChange).toHaveBeenCalledTimes(1)
    const next = (onTreeChange as ReturnType<typeof vi.fn>).mock.calls[0]![0] as PhaseNode[]
    expect(next[0]!.open).toBe(true)
    expect(onSave).not.toHaveBeenCalled()
  })

  it('双击改名 → onSave 收到改名后的树（业务数据必须落库）', () => {
    const { onSave, onTreeChange } = setup()
    fireEvent.doubleClick(screen.getByText('尽职调查'))
    const input = document.querySelector('input[min-w]') ?? document.querySelector('input')!
    fireEvent.change(input, { target: { value: '尽调（改）' } })
    fireEvent.keyDown(input, { key: 'Enter' })
    expect(onSave).toHaveBeenCalledTimes(1)
    const next = (onSave as ReturnType<typeof vi.fn>).mock.calls[0]![0] as PhaseNode[]
    expect(next[0]!.name).toBe('尽调（改）')
    expect(onTreeChange).not.toHaveBeenCalled()
  })

  it('点交付物 → onOpenDeliverable', () => {
    const { onOpenDeliverable } = setup()
    fireEvent.click(document.querySelector('tr[data-phase-row] td')!)
    // 展开后再点交付物（tree 是 props，需展开态来自 props.open）
    expect(onOpenDeliverable).not.toHaveBeenCalled()
  })

  it('props.open=true 时交付物可点并回调', () => {
    const { onOpenDeliverable } = setup({ tree: [{ ...TREE[0]!, open: true }] })
    fireEvent.click(screen.getByRole('button', { name: /《尽调报告》/ }))
    expect(onOpenDeliverable).toHaveBeenCalledWith(
      expect.objectContaining({ name: '《尽调报告》', subpath: 'p/a.pdf' }),
    )
  })

  it('「＋ 起草」→ 打开起草弹窗（创建，不跳页）', () => {
    const { onDraftInto } = setup({ tree: [{ ...TREE[0]!, open: true }] })
    fireEvent.click(screen.getByRole('button', { name: '＋ 起草' }))
    expect(screen.getByText('从 0 起草')).toBeTruthy()
    // 尚未提交 → 不进 onDraftInto
    expect(onDraftInto).not.toHaveBeenCalled()
  })
})

describe('创建动作', () => {
  it('「＋ 新增交付物」提交后走 onTreeChange 并提示落点', () => {
    const { onTreeChange } = setup()
    fireEvent.click(screen.getByRole('button', { name: /新增交付物/ }))
    fireEvent.change(screen.getByPlaceholderText('《文书名称》'), { target: { value: '清算方案' } })
    fireEvent.click(screen.getByRole('button', { name: '记入' }))
    const next = (onTreeChange as ReturnType<typeof vi.fn>).mock.calls[0]![0] as PhaseNode[]
    expect(next[0]!.deliverables.map((d) => d.name)).toContain('《清算方案》')
    expect(toast.success).toHaveBeenCalledWith('已新增交付物 · 待起草', { description: '落在「尽职调查」' })
  })

  it('「从 0 起草」提交后走 onDraftInto（落到选中阶段 + 打开编辑器）', () => {
    const { onDraftInto } = setup()
    fireEvent.click(screen.getByRole('button', { name: /从 0 起草/ }))
    fireEvent.change(screen.getByPlaceholderText('《文书名称》'), { target: { value: '职工安置方案' } })
    fireEvent.change(screen.getByPlaceholderText(/写给 AI 的话/), { target: { value: '按法定标准' } })
    fireEvent.click(screen.getByRole('button', { name: '起草并打开' }))
    expect(onDraftInto).toHaveBeenCalledWith('a', '职工安置方案')
  })

  it('「设计阶段」打开 960 宽的两栏编辑器（手工设计 + 交给 Bot）', () => {
    setup()
    fireEvent.click(screen.getByRole('button', { name: /设计阶段/ }))
    expect(screen.getByText('手工设计')).toBeTruthy()
    // AI 页签不再自带对话（那套规则引擎已删），只把草稿交给 Bot
    expect(screen.getByText('✦ 交给 Bot')).toBeTruthy()
  })
})

describe('脚注', () => {
  it('有 note 时同时给出完成计数，且写明数的是阶段', () => {
    setup({ note: '与合同文件夹同步' })
    expect(screen.getByText('与合同文件夹同步')).toBeTruthy()
    // 「已完成」不够：上方读数条里还有「交付物 x/y」，不写清分母就会被读成同一个指标
    expect(screen.getByText('阶段已完成 1 / 1')).toBeTruthy()
  })

  it('无 note 时不渲染脚注', () => {
    setup()
    expect(screen.queryByText(/阶段已完成/)).toBeNull()
  })
})
