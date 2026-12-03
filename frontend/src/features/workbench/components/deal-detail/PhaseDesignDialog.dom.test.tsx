// @vitest-environment jsdom
/**
 * 设计阶段弹窗：两页签（手工设计 / ✦ 交给 Bot）+ 草稿的起稿与提交。
 *
 * 钉的都是「草稿会不会丢 / 会不会写错库」这一类：
 * 1. **取消 = 丢弃草稿**：取消、✕、交给 Bot 三条出口都只是关窗，绝不调 `onSave`。
 * 2. **保存前剪掉没填名字的行**（加了行没填名字 = 不要这一行）；全空时**不许**提交
 *    空树，要拦住并提示「至少要有一个阶段」。
 * 3. **每次打开从最新树重新起稿**（草稿是深拷贝）；Bot 写回（`seed`）时即使弹窗已经
 *    开着也要换成它，并把页签切回可编辑的「手工设计」——律师接下来要核对/修改，
 *    不是继续在「交给 Bot」页看摘要。
 * 4. 交给 Bot 时把项目上下文一并带过去（`contractId` + 项目名），免得它再问一次。
 */
import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }))
vi.mock('@/features/copilot/launch', () => ({ prefillCopilot: vi.fn() }))

import { toast } from 'sonner'

import { prefillCopilot } from '@/features/copilot/launch'
import { PhaseDesignDialog } from './PhaseDesignDialog'
import type { PhaseNode } from './special-phase-tree'

function node(over: Partial<PhaseNode> = {}): PhaseNode {
  return { key: 'ph_1', name: '尽职调查', acceptance: '', open: false, startDate: '', folders: [], deliverables: [], ...over }
}

type Props = Parameters<typeof PhaseDesignDialog>[0]

const HANDLERS = { onOpenChange: vi.fn(), onSave: vi.fn() }

function renderDialog(over: Partial<Props> = {}) {
  return render(
    <PhaseDesignDialog
      open
      tree={[node({ key: 'ph_1', name: '尽职调查' }), node({ key: 'ph_2', name: '方案设计' })]}
      dealTitle="某某酒店顾问项目"
      contractId={42}
      {...HANDLERS}
      {...over}
    />,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('PhaseDesignDialog：起稿与两页签', () => {
  it('打开时默认在「手工设计」页签，副标题说明阶段就是办案目录下的子文件夹', () => {
    renderDialog()

    expect(screen.getByText('设计阶段')).toBeTruthy()
    expect(screen.getByText('阶段即办案目录下的子文件夹，改名/重排同步')).toBeTruthy()
    expect(screen.getByText('双击阶段名可改 · →/← 调整层级')).toBeTruthy()
    expect(screen.getByText('尽职调查')).toBeTruthy()
    expect(screen.getByText('方案设计')).toBeTruthy()

    // 两个页签可来回切（切回来要能在左栏继续改主线，而不是只剩摘要）
    fireEvent.click(screen.getByRole('button', { name: '✦ 交给 Bot' }))
    expect(screen.getByText('对话在右侧 Bot 继续')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '手工设计' }))
    expect(screen.getByText('双击阶段名可改 · →/← 调整层级')).toBeTruthy()
  })

  it('关掉（open=false）时内容不渲染', () => {
    renderDialog({ open: false })

    expect(screen.queryByText('设计阶段')).toBeNull()
  })

  it('切到「✦ 交给 Bot」后改成对话口径的提示，并能把草稿连项目上下文一起交出去', () => {
    const { onOpenChange } = HANDLERS
    renderDialog()

    fireEvent.click(screen.getByRole('button', { name: '✦ 交给 Bot' }))
    expect(screen.getByText('草稿（2 个阶段）')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '把草稿交给 Bot' }))
    expect(prefillCopilot).toHaveBeenCalledTimes(1)
    const [prompt, context] = vi.mocked(prefillCopilot).mock.calls[0] ?? []
    expect(prompt).toContain('【设计阶段】项目：某某酒店顾问项目')
    expect(prompt).toContain('1. 尽职调查')
    expect(context).toEqual({ origin: 'contract', refId: 42, title: '某某酒店顾问项目' })
    // 交给 Bot 之后本弹窗要让位（Bot 面板成为唯一的活动对话界面）
    expect(onOpenChange).toHaveBeenCalledWith(false)
    expect(HANDLERS.onSave).not.toHaveBeenCalled()
  })

  it('没有合同 id 时不带上下文（纯聊天入口不能编一个 refId 出来）', () => {
    renderDialog({ contractId: null })

    fireEvent.click(screen.getByRole('button', { name: '✦ 交给 Bot' }))
    fireEvent.click(screen.getByRole('button', { name: '把草稿交给 Bot' }))
    expect(vi.mocked(prefillCopilot).mock.calls[0]?.[1]).toBeUndefined()
  })
})

describe('PhaseDesignDialog：保存与取消', () => {
  it('保存前剪掉没填名字的行，只把有名字的整树交上去', () => {
    const { onOpenChange, onSave } = HANDLERS
    renderDialog({
      tree: [node({ key: 'a', name: '尽职调查' }), node({ key: 'b', name: '   ' })],
    })

    fireEvent.click(screen.getByRole('button', { name: '保存阶段' }))
    expect(onSave).toHaveBeenCalledTimes(1)
    const saved = onSave.mock.calls[0]?.[0] as PhaseNode[]
    expect(saved.map((n) => n.name)).toEqual(['尽职调查'])
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })

  it('一个阶段都没有名字时拦住提交：不写库，也不关窗', () => {
    const { onOpenChange, onSave } = HANDLERS
    renderDialog({ tree: [] })

    expect(screen.getByText('还没有阶段')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '保存阶段' }))
    expect(toast.error).toHaveBeenCalledWith('至少要有一个阶段')
    expect(onSave).not.toHaveBeenCalled()
    expect(onOpenChange).not.toHaveBeenCalled()
  })

  it('取消与 ✕ 都只关窗，绝不提交草稿', () => {
    const { onOpenChange, onSave } = HANDLERS
    renderDialog()

    fireEvent.click(screen.getByRole('button', { name: '取消' }))
    // ✕ 按钮的可访问名就是那个字符，title 只作悬浮提示
    fireEvent.click(screen.getByRole('button', { name: '✕' }))
    expect(onOpenChange).toHaveBeenCalledTimes(2)
    expect(onOpenChange).toHaveBeenNthCalledWith(1, false)
    expect(onOpenChange).toHaveBeenNthCalledWith(2, false)
    expect(onSave).not.toHaveBeenCalled()
  })

  it('saving 为真时按钮写「保存中…」并禁用（防重复提交）', () => {
    renderDialog({ saving: true })

    const button = screen.getByRole('button', { name: '保存中…' })
    expect((button as HTMLButtonElement).disabled).toBe(true)
  })
})

describe('PhaseDesignDialog：Bot 写回的草稿（seed）', () => {
  it('seed 非空时以它为起稿底稿，而不是打开时的那棵树', () => {
    renderDialog({ tree: [node({ key: 'a', name: '旧主线' })], seed: [node({ key: 's', name: 'Bot 写的阶段' })] })

    expect(screen.getByText('Bot 写的阶段')).toBeTruthy()
    expect(screen.queryByText('旧主线')).toBeNull()
  })

  it('弹窗开着时 Bot 又写回一版：重新起稿并切回可编辑的「手工设计」页', () => {
    const { rerender } = renderDialog({ seed: [node({ key: 's1', name: 'Bot 第一版' })] })

    fireEvent.click(screen.getByRole('button', { name: '✦ 交给 Bot' }))
    expect(screen.getByText('对话在右侧 Bot 继续')).toBeTruthy()

    const seed2 = [node({ key: 's2', name: 'Bot 第二版' })]
    rerender(<PhaseDesignDialog open tree={[]} dealTitle="某某酒店顾问项目" contractId={42} {...HANDLERS} seed={seed2} />)

    expect(screen.getByText('Bot 第二版')).toBeTruthy()
    // 写回后要能直接改：页签被切回「手工设计」
    expect(screen.getByText('双击阶段名可改 · →/← 调整层级')).toBeTruthy()
  })

  it('同一份 seed 期间上游树刷新，不会覆盖律师正在改的草稿', () => {
    const seed = [node({ key: 's1', name: 'Bot 写回' })]
    const { rerender } = renderDialog({ tree: [], seed })

    rerender(<PhaseDesignDialog open tree={[node({ key: 't', name: '服务端新树' })]} dealTitle="某某酒店顾问项目" contractId={42} {...HANDLERS} seed={seed} />)

    expect(screen.getByText('Bot 写回')).toBeTruthy()
    expect(screen.queryByText('服务端新树')).toBeNull()
  })
})
