// @vitest-environment jsdom
/**
 * 利冲展示层接线：chip 上的徽标（`PartyChips` + 真实 `ConflictBadge`）与右侧详情栏
 * （`ConflictSidePanel`）。
 *
 * 旧版详情是 chip 上的浮窗，测试也就只能验「点徽标 → 浮窗出现」。现在详情开在右侧栏
 * （对话框右列 / 项目编辑页贴视口右侧），所以这里钉三件事：
 * - 徽标只负责把「点的是谁」报上去（选中态归右栏的宿主，chip 不知道栏长什么样）；
 * - 详情栏自己把结论、命中、**判决依据**（OA 标注 / OA 客户字段）说全；
 * - 「没查成」的详情必须能直接重查（否则律师只有「跳过利冲去立项」一条路）。
 * 徽标与右栏的端到端接线由 `NewProjectDialog.dom.test.tsx` 覆盖。
 */
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { ConflictSidePanel, type ConflictLookup } from '../ConflictPanel'
import { NewProjectSidebar } from './NewProjectSidebar'
import { PartyChips } from './PartyChips'

const NOT_CHECKED: ConflictLookup = {
  loading: false,
  result: { verdict: 'unknown', advice: '', total: 0, hits: [], degraded_reason: 'OA 登录态已失效' },
  error: null,
}

/**
 * 真实形状（已脱敏）：一案多当事人——客户字段只写了自然人甲，同案公司被判「本所客户」，
 * 依据是 OA 对该主体本人的标注（`party_type`）。这正是「明明是我们自己的案子」那类命中的样子。
 */
const CO_CLIENT: ConflictLookup = {
  loading: false,
  error: null,
  result: {
    verdict: 'review',
    advice: '命中的是本所已经代理过的同一方',
    total: 1,
    degraded_reason: null,
    hits: [
      {
        role: '本所客户',
        project_name: '某某律师函',
        project_no: 'OA0007',
        customer_name: '康某某',
        status: '在办中',
        status_open: true,
        manager_name: '王律师',
        relation: '',
        apptype: '诉讼',
        card_no: '',
        party_type: '客户名称',
        manager_is_me: true,
      },
    ],
  },
}

/** 同侧在办、但案子是**别人**在办：撞单，要核（与「自己的案子」成对钉住） */
const COLLEAGUE_CASE: ConflictLookup = {
  ...CO_CLIENT,
  result: {
    ...CO_CLIENT.result!,
    hits: [{ ...CO_CLIENT.result!.hits[0]!, manager_is_me: false }],
  },
}

/** 同侧在办、负责人是同律师团队成员：视同自己经手，无冲突，但要标「（同团队）」 */
const TEAMMATE_CASE: ConflictLookup = {
  ...CO_CLIENT,
  result: {
    ...CO_CLIENT.result!,
    verdict: 'none',
    advice: '命中的都是你所在律师团队成员经手的案子（同一方、在办或已结案），按同一律师团队不构成立场冲突。',
    hits: [{ ...CO_CLIENT.result!.hits[0]!, manager_is_me: false, manager_is_teammate: true }],
  },
}

/** 命中都在自己手里：后端已判「无冲突」，但要带一句「凭什么」——不能显示成压根没命中 */
const OWN_CASE: ConflictLookup = {
  loading: false,
  error: null,
  result: {
    verdict: 'none',
    advice: '命中的都是你自己经手的案子（同一方、在办或已结案），不构成立场冲突，不碍立项；',
    total: 1,
    degraded_reason: null,
    hits: CO_CLIENT.result!.hits,
  },
}

const PARTIES = [{ name: '乙实业', clientId: 9, role: 'OPPOSING' as const }]

describe('PartyChips 利冲徽标', () => {
  it('点徽标把「点的是这一位」报上去（详情由右侧栏渲染，chip 里不出浮窗）', () => {
    const onSelectConflict = vi.fn()
    render(
      <PartyChips
        parties={PARTIES}
        cause=""
        conflicts={{ 乙实业: CO_CLIENT }}
        onSelectConflict={onSelectConflict}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: '要核 1' }))

    expect(onSelectConflict).toHaveBeenCalledWith('乙实业')
    expect(screen.queryByText(/命中的是本所已经代理过的同一方/)).toBeNull()
  })

  it('详情正开着时徽标标记展开态，再点一次是收起（报 null，不是又开一层）', () => {
    const onSelectConflict = vi.fn()
    render(
      <PartyChips
        parties={PARTIES}
        cause=""
        conflicts={{ 乙实业: CO_CLIENT }}
        selectedConflict="乙实业"
        onSelectConflict={onSelectConflict}
      />,
    )

    const badge = screen.getByRole('button', { name: '要核 1' })
    expect(badge.getAttribute('aria-expanded')).toBe('true')

    fireEvent.click(badge)
    expect(onSelectConflict).toHaveBeenCalledWith(null)
  })
})

describe('ConflictSidePanel 详情栏', () => {
  it('说清结论、命中、判决依据：OA 标注与 OA 客户字段都上屏', () => {
    render(<ConflictSidePanel name="乙实业" lookup={CO_CLIENT} onClose={vi.fn()} />)

    expect(screen.getByText('乙实业')).toBeTruthy()
    expect(screen.getByText('命中的是本所已经代理过的同一方')).toBeTruthy()
    expect(screen.getByText('某某律师函')).toBeTruthy()
    expect(screen.getByText('本案地位 客户名称')).toBeTruthy()
    expect(screen.getByText('OA 客户 康某某')).toBeTruthy()
    // 「是谁的案子」必须上屏：绿色（自己的案子）与黄色（别人的案子）全靠这一行说清楚
    expect(screen.getByText('负责人 王律师（你负责）')).toBeTruthy()
    expect(screen.getByText('预查结果，正式结论以 OA 立项申请里的利冲审批为准')).toBeTruthy()
    // 两个身份标签就地解释一句：不解释，「案中他方」在律师眼里就是「自家案子被判成对方」
    expect(screen.getByText(/「本所客户」= 那件案子里我们代理的就是这个人/)).toBeTruthy()
  })

  it('别人的在办案：同样显示命中，但没有「你负责」标记', () => {
    render(<ConflictSidePanel name="乙实业" lookup={COLLEAGUE_CASE} />)

    expect(screen.getByText('负责人 王律师')).toBeTruthy()
    expect(screen.queryByText(/你负责/)).toBeNull()
  })

  it('同律师团队成员经办的案子：无冲突，负责人标「（同团队）」', () => {
    render(<ConflictSidePanel name="乙实业" lookup={TEAMMATE_CASE} onClose={vi.fn()} />)

    expect(screen.getAllByText('无冲突').length).toBeGreaterThan(0)
    expect(screen.getByText('负责人 王律师（同团队）')).toBeTruthy()
    expect(screen.queryByText(/你负责/)).toBeNull()
  })

  it('命中全在自己手里的「无冲突」也要列出命中与理由', () => {
    render(<ConflictSidePanel name="乙实业" lookup={OWN_CASE} onClose={vi.fn()} />)

    expect(screen.getAllByText('无冲突').length).toBeGreaterThan(0)
    expect(screen.getByText(/你自己经手的案子/)).toBeTruthy()
    expect(screen.getByText('某某律师函')).toBeTruthy()
  })

  it('「没查成」的详情能直接重查；没接重查回调就不出按钮', () => {
    const onRetry = vi.fn()
    const { unmount } = render(
      <ConflictSidePanel name="乙实业" lookup={NOT_CHECKED} onRetry={onRetry} onClose={vi.fn()} />,
    )

    expect(screen.getByText(/没查成：OA 登录态已失效/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '重查' }))
    expect(onRetry).toHaveBeenCalledTimes(1)
    unmount()

    render(<ConflictSidePanel name="乙实业" lookup={NOT_CHECKED} />)
    expect(screen.queryByRole('button', { name: '重查' })).toBeNull()
  })

  it('关闭按钮把栏交回宿主（不是自己藏起来）', () => {
    const onClose = vi.fn()
    render(<ConflictSidePanel name="乙实业" lookup={CO_CLIENT} onClose={onClose} />)

    fireEvent.click(screen.getByLabelText('关闭利冲详情'))
    expect(onClose).toHaveBeenCalledTimes(1)
  })
})

describe('PartyChips 建档浮层的开合', () => {
  it('点「＋」打开建档浮层，再点一次收起（不是叠一层）', () => {
    render(
      <PartyChips
        parties={[{ name: '张三', clientId: null, role: 'PRINCIPAL' }]}
        cause=""
        conflicts={{}}
        onCreateClient={vi.fn()}
      />,
    )

    fireEvent.click(screen.getByLabelText('给「张三」建档'))
    expect(screen.getByText('给「张三」建档')).toBeTruthy()

    fireEvent.click(screen.getByLabelText('给「张三」建档'))
    expect(screen.queryByText('给「张三」建档')).toBeNull()
  })
})

describe('NewProjectSidebar 右列铺满与空状态', () => {
  it('多条命中：卡片列表是唯一的滚动节点（flex-1 min-h-0 overflow-y-auto），面板不设死高度上限', () => {
    const hits = Array.from({ length: 13 }, (_, i) => ({
      ...CO_CLIENT.result!.hits[0]!,
      project_no: `OA${String(i + 1).padStart(4, '0')}`,
      project_name: `测试案件 ${i + 1}`,
    }))
    const many: ConflictLookup = {
      ...CO_CLIENT,
      result: { ...CO_CLIENT.result!, total: hits.length, hits },
    }
    render(
      <NewProjectSidebar
        conflictName="乙实业"
        conflictLookup={many}
        parties={PARTIES}
        onCloseConflict={vi.fn()}
        onRetryConflict={vi.fn()}
        loginOpen={false}
        onLoginSuccess={vi.fn()}
      />,
    )

    const list = screen.getByTestId('conflict-hit-list')
    expect(list.className).toContain('flex-1')
    expect(list.className).toContain('min-h-0')
    expect(list.className).toContain('overflow-y-auto')
    expect(list.children).toHaveLength(13)
    expect(screen.getByText('共 13 条命中')).toBeTruthy()
    expect(screen.queryByText(/max-h-/)).toBeNull()
  })

  it('查过但 0 命中：显示紧凑的「无利冲命中」空状态，不拉长面板', () => {
    const empty: ConflictLookup = {
      loading: false,
      error: null,
      result: {
        verdict: 'none',
        advice: '没命中任何相关案件，可以接。',
        total: 0,
        hits: [],
        degraded_reason: null,
      },
    }
    render(
      <NewProjectSidebar
        conflictName="乙实业"
        conflictLookup={empty}
        parties={PARTIES}
        onCloseConflict={vi.fn()}
        onRetryConflict={vi.fn()}
        loginOpen={false}
        onLoginSuccess={vi.fn()}
      />,
    )

    expect(screen.getByRole('status').textContent).toContain('无利冲命中')
    expect(screen.queryByTestId('conflict-hit-list')).toBeNull()
    expect(document.querySelector('aside')?.className).toContain('sm:self-start')
  })

  it('没有当事人可查、也没有扫码登录：整列不渲染', () => {
    const { container } = render(
      <NewProjectSidebar
        conflictName={null}
        conflictLookup={undefined}
        parties={PARTIES}
        onCloseConflict={vi.fn()}
        onRetryConflict={vi.fn()}
        loginOpen={false}
        onLoginSuccess={vi.fn()}
      />,
    )

    expect(container.firstChild).toBeNull()
  })
})
