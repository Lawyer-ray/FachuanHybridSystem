// @vitest-environment jsdom
/**
 * 归档工具栏（`ArchiveToolbar`）的**准入与禁用**契约。
 *
 * 这一排按钮决定「能不能把一个项目归档」，所以钉的不是排版而是四件真出过事的事：
 *
 * 1. **「提交归档到 OA」只在本次真的产出了 5-Final 卷宗之后才可用**。它要拿磁盘绝对路径
 *    去反查合同、再让 Playwright 上传；没有整卷时点它只会得到一个后端 400。禁用时按钮
 *    **仍然渲染**（消失会让人以为「这里没这项」），原因写在 title 上。
 * 2. **OA 会话在跑时必须禁用**：允许再点会建出第二个会话，OA 里就多一份重复卷宗。
 * 3. **「确认归档」缺项时禁用并把缺项原因挂 title**——这个动作不可逆（连带把名下案件结案），
 *    不能靠一句 toast 拦。
 * 4. **破坏性动作收在「⋯」里**：清空材料的入口只能在菜单里，不能混进常驻按钮
 *    （它和「生成」长得像，误点代价是文件全没）。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { ArchiveToolbar } from './ArchiveToolbar'

type ToolbarProps = React.ComponentProps<typeof ArchiveToolbar>

function renderToolbar(over: Partial<ToolbarProps> = {}) {
  const props: ToolbarProps = {
    busy: null,
    onGenerateFolder: vi.fn(),
    onOpenSync: vi.fn(),
    onSubmitOA: vi.fn(),
    canSubmitOA: true,
    oaRunning: false,
    onOpenMatchMap: vi.fn(),
    onSyncCaseMaterials: vi.fn(),
    onResetResync: vi.fn(),
    onScaleA4: vi.fn(),
    onLearnRules: vi.fn(),
    onExportRules: vi.fn(),
    onOpenOA: vi.fn(),
    onRequestClearAll: vi.fn(),
    canArchive: true,
    onConfirmArchive: vi.fn(),
    ...over,
  }
  return { props, ...render(<ArchiveToolbar {...props} />) }
}

/** 打开「⋯」菜单：radix 的触发器只认 pointerdown，click 不会展开 */
async function openMenu() {
  fireEvent.pointerDown(screen.getByRole('button', { name: '更多归档动作' }))
  return screen.findByRole('menu')
}

describe('常驻按钮：主次分层但每颗都能点', () => {
  it('生成 / 同步 / 提交 OA / 确认归档 四颗常驻；日常动作与收尾动作各就各位', () => {
    const { props } = renderToolbar()
    for (const name of ['生成归档文件夹', '从合同文件夹同步', '提交归档到 OA', '确认归档']) {
      expect(screen.getByRole('button', { name })).toBeTruthy()
    }
    fireEvent.click(screen.getByRole('button', { name: '生成归档文件夹' }))
    expect(props.onGenerateFolder).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole('button', { name: '从合同文件夹同步' }))
    expect(props.onOpenSync).toHaveBeenCalledTimes(1)
  })

  it('生成中：生成按钮转圈并禁用（同一时间只跑一件事）', () => {
    const { props } = renderToolbar({ busy: 'generate' })
    const btn = screen.getByRole('button', { name: '生成归档文件夹' }) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
    fireEvent.click(btn)
    expect(props.onGenerateFolder).not.toHaveBeenCalled()
  })
})

describe('提交归档到 OA：只在真有 5-Final 卷宗时可用', () => {
  it('还没生成整卷 → 按钮在但禁用，title 说明「先生成归档文件夹」', () => {
    const { props } = renderToolbar({ canSubmitOA: false })
    const btn = screen.getByRole('button', { name: '提交归档到 OA' }) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
    expect(btn.getAttribute('title')).toBe('先生成归档文件夹：只有产出了「5-Final案卷材料」才能提交')
    fireEvent.click(btn)
    expect(props.onSubmitOA).not.toHaveBeenCalled()
  })

  it('有整卷 → 可点，title 换成「后台跑，不弹浏览器」的口径', () => {
    const { props } = renderToolbar({ canSubmitOA: true })
    const btn = screen.getByRole('button', { name: '提交归档到 OA' }) as HTMLButtonElement
    expect(btn.disabled).toBe(false)
    expect(btn.getAttribute('title')).toContain('不弹浏览器')
    fireEvent.click(btn)
    expect(props.onSubmitOA).toHaveBeenCalledTimes(1)
  })

  it('OA 会话在跑 → 禁用（再点会建出第二个会话）', () => {
    const { props } = renderToolbar({ canSubmitOA: true, oaRunning: true })
    const btn = screen.getByRole('button', { name: '提交归档到 OA' }) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
    fireEvent.click(btn)
    expect(props.onSubmitOA).not.toHaveBeenCalled()
  })
})

describe('确认归档：不可逆动作的准入', () => {
  it('缺必填项 → 禁用，缺项原因挂在 title 上（不是一句 toast）', () => {
    const { props } = renderToolbar({
      canArchive: false,
      archiveHint: '必填案卷还缺 3 项：监督卡、判决书、送达回证',
    })
    const btn = screen.getByRole('button', { name: '确认归档' }) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
    expect(btn.closest('span')?.getAttribute('title')).toBe('必填案卷还缺 3 项：监督卡、判决书、送达回证')
    fireEvent.click(btn)
    expect(props.onConfirmArchive).not.toHaveBeenCalled()
  })

  it('必填齐备 → 可点，title 换成「不可逆」的提醒', () => {
    const { props } = renderToolbar({ canArchive: true })
    const btn = screen.getByRole('button', { name: '确认归档' }) as HTMLButtonElement
    expect(btn.disabled).toBe(false)
    expect(btn.closest('span')?.getAttribute('title')).toBe('确认归档这个项目（不可逆）')
    fireEvent.click(btn)
    expect(props.onConfirmArchive).toHaveBeenCalledTimes(1)
  })
})

describe('「⋯」更多动作：偶尔补一次的动作收在菜单里', () => {
  it('菜单里是完整的 8 项（含破坏性的「清空全部材料」）', async () => {
    renderToolbar()
    await openMenu()

    const expected = [
      /同步案件材料…（先看映射）/,
      /直接同步案件材料/,
      /重置并重新同步/,
      /A4 缩放/,
      /学习分类规则/,
      /导出分类规则/,
      /打开 OA 归档页/,
      /清空全部材料…/,
    ]
    for (const name of expected) {
      expect(screen.getByRole('menuitem', { name })).toBeTruthy()
    }
  })

  it('点菜单项只唤自己那颗回调，不靠跨线（以破坏性的那颗为例）', async () => {
    const { props } = renderToolbar()
    await openMenu()
    fireEvent.click(screen.getByRole('menuitem', { name: /清空全部材料…/ }))

    expect(props.onRequestClearAll).toHaveBeenCalledTimes(1)
    // 其余七个都不该被顺带触发
    expect(props.onOpenMatchMap).not.toHaveBeenCalled()
    expect(props.onSyncCaseMaterials).not.toHaveBeenCalled()
    expect(props.onResetResync).not.toHaveBeenCalled()
    expect(props.onScaleA4).not.toHaveBeenCalled()
    expect(props.onLearnRules).not.toHaveBeenCalled()
    expect(props.onExportRules).not.toHaveBeenCalled()
    expect(props.onOpenOA).not.toHaveBeenCalled()
  })

  it('正在跑的菜单项禁用：sync 时两条同步都锁、a4 时只锁 A4 缩放', async () => {
    renderToolbar({ busy: 'sync' })
    await openMenu()
    expect(screen.getByRole('menuitem', { name: /同步案件材料…（先看映射）/ }).getAttribute('aria-disabled')).toBe('true')
    expect(screen.getByRole('menuitem', { name: /直接同步案件材料/ }).getAttribute('aria-disabled')).toBe('true')
    // 别的动作不受牵连
    expect(screen.getByRole('menuitem', { name: /A4 缩放/ }).getAttribute('aria-disabled')).toBeNull()
  })

  it('「清空全部材料」是菜单里的红字项，不与常驻按钮混在一起', async () => {
    renderToolbar()
    // 常驻区没有清空入口（它和「生成」长得像，误点代价是文件全没）
    expect(screen.queryByRole('button', { name: /清空全部材料/ })).toBeNull()
    await openMenu()
    const item = screen.getByRole('menuitem', { name: /清空全部材料…/ })
    expect(item.className).toContain('text-status-red-fg')
  })

  it('菜单项的忙碌态：a4 时「A4 缩放」禁用（它本来没有图标位，忙碌时换成转圈）', async () => {
    const { props } = renderToolbar({ busy: 'a4' })
    await openMenu()
    const item = screen.getByRole('menuitem', { name: /A4 缩放/ }) as HTMLElement
    expect(item.getAttribute('aria-disabled')).toBe('true')
    fireEvent.click(item)
    // radix 对 disabled 的 item 不发 onSelect
    await waitFor(() => expect(props.onScaleA4).not.toHaveBeenCalled())
  })
})
