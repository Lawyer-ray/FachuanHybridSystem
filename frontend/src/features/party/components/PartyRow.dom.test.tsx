// @vitest-environment jsdom
/**
 * 当事人库一行（`PartyRow`）的交互面。
 *
 * 钉住三件事：
 * 1. **三条入口落到同一个回调**：左键点行 / 右键点行 / 👁（含 Enter·Space 等价物）都只调
 *    一次 `onPreview`——开重了就是两层抽屉；
 * 2. **行内控件不冒泡**：勾选框只管勾选、姓名链接仍开新窗口 360，都不许顺手开抽屉
 *    （否则「点一下人名去看 360」会同时弹出速览，人也丢了原页面）；
 * 3. **右键吃掉浏览器原生菜单**：`contextmenu` 必须 `preventDefault()`，否则 macOS 上
 *    会出现「原生菜单 + 我们的抽屉」两层叠加。
 *
 * 对位范本：`workbench/components/DealRow.dom.test.tsx`（同一套行级交互口径）。
 */
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { PartyListItem } from '../types'
import { PartyRow } from './PartyRow'

function party(over: Partial<PartyListItem> = {}): PartyListItem {
  return {
    id: 7,
    name: '张三',
    phone: '13800000000', // privacy-allow：测试夹具（虚构手机号）
    client_type: 'natural',
    is_our_client: true,
    id_number: null,
    case_count: 2,
    contract_count: 1,
    identity_doc_status: 'complete',
    duplicate_group: null,
    updated_at: '2026-09-01T09:00:00',
    ...over,
  }
}

function renderRow(over: Partial<PartyListItem> = {}) {
  const onPreview = vi.fn()
  const onToggle = vi.fn()
  const view = render(
    <table>
      <tbody>
        <PartyRow party={party(over)} selected={false} onToggle={onToggle} onPreview={onPreview} />
      </tbody>
    </table>,
  )
  const row = view.baseElement.querySelector('tbody tr') as HTMLTableRowElement
  return { ...view, row, onPreview, onToggle }
}

describe('PartyRow：三条入口都开同一个抽屉', () => {
  it('左键点行 → onPreview 一次，不动勾选', () => {
    const { row, onPreview, onToggle } = renderRow()
    fireEvent.click(row)
    expect(onPreview).toHaveBeenCalledWith(7)
    expect(onPreview).toHaveBeenCalledTimes(1)
    expect(onToggle).not.toHaveBeenCalled()
  })

  it('右键点行 → 吃掉原生菜单 + onPreview', () => {
    const { row, onPreview } = renderRow()
    // fireEvent 返回 dispatchEvent 的结果：preventDefault 生效时为 false
    expect(fireEvent.contextMenu(row)).toBe(false)
    expect(onPreview).toHaveBeenCalledWith(7)
    expect(onPreview).toHaveBeenCalledTimes(1)
  })

  it('👁 按钮 → onPreview 恰一次（stopPropagation 不重复触发）', () => {
    const { onPreview } = renderRow()
    fireEvent.click(screen.getByRole('button', { name: '预览 张三（#7）' }))
    expect(onPreview).toHaveBeenCalledTimes(1)
    expect(onPreview).toHaveBeenCalledWith(7)
  })

  it('Enter / Space 等价 👁；其它键不触发', () => {
    const { row, onPreview } = renderRow()
    fireEvent.keyDown(row, { key: 'Enter' })
    expect(onPreview).toHaveBeenCalledTimes(1)
    fireEvent.keyDown(row, { key: ' ' })
    expect(onPreview).toHaveBeenCalledTimes(2)
    fireEvent.keyDown(row, { key: 'a' })
    fireEvent.keyDown(row, { key: 'Escape' })
    expect(onPreview).toHaveBeenCalledTimes(2)
  })
})

describe('PartyRow：可访问性（本仓没有 jsx-a11y，只能靠用例）', () => {
  it('同名两行：👁 的可访问名带编号，且各自落到自己那一行', () => {
    const onPreviewA = vi.fn()
    const onPreviewB = vi.fn()
    render(
      <table>
        <tbody>
          <PartyRow party={party({ id: 7, name: '张三' })} selected={false} onToggle={vi.fn()} onPreview={onPreviewA} />
          <PartyRow party={party({ id: 8, name: '张三' })} selected={false} onToggle={vi.fn()} onPreview={onPreviewB} />
        </tbody>
      </table>,
    )
    // 读屏能区分两行（同名是当事人库的常态：有 duplicate_group 与「重复候选」徽章）
    fireEvent.click(screen.getByRole('button', { name: '预览 张三（#8）' }))
    expect(onPreviewB).toHaveBeenCalledWith(8)
    expect(onPreviewA).not.toHaveBeenCalled()
  })

  it('行是可聚焦的（Tab 到行上按 Enter 能开抽屉），这个决定被显式锁住', () => {
    const { row } = renderRow()
    expect(row.getAttribute('tabindex')).toBe('0')
  })
})

describe('PartyRow：行内控件不触发行级动作', () => {
  it('勾选框只勾选，不开抽屉', () => {
    const { onPreview, onToggle } = renderRow()
    fireEvent.click(screen.getByLabelText('选择 张三'))
    expect(onToggle).toHaveBeenCalledWith(7)
    expect(onPreview).not.toHaveBeenCalled()
  })

  it('姓名链接仍是新窗口 360，不开抽屉', () => {
    // jsdom 不实现导航：点 target=_blank 的锚点只会打印一条 "Not implemented"，
    // 断言的是 href/target 与「没有开抽屉」，与跳转本身无关。
    const { onPreview } = renderRow()
    const link = screen.getByRole('link', { name: '张三' })
    fireEvent.click(link)
    expect(onPreview).not.toHaveBeenCalled()
    expect(link.getAttribute('href')).toBe('/clients/7')
    expect(link.getAttribute('target')).toBe('_blank')
  })

  it('点姓名后的 SVG 箭头也不开抽屉（SVGElement 曾整条绕过排除集）', () => {
    const { onPreview } = renderRow()
    const svg = screen.getByRole('link', { name: '张三' }).querySelector('svg')
    expect(svg).toBeTruthy()
    fireEvent.click(svg as SVGElement)
    expect(onPreview).not.toHaveBeenCalled()
  })

  it('右键落在姓名链接上：放行浏览器原生菜单（「复制链接地址」），不开抽屉', () => {
    const { onPreview } = renderRow()
    // 未 preventDefault → fireEvent 返回 true
    expect(fireEvent.contextMenu(screen.getByRole('link', { name: '张三' }))).toBe(true)
    expect(onPreview).not.toHaveBeenCalled()
  })

  it('键盘事件落在行内按钮上时不重复触发行级动作', () => {
    const { onPreview } = renderRow()
    fireEvent.keyDown(screen.getByRole('button', { name: '预览 张三（#7）' }), { key: 'Enter' })
    // 只有按钮自己的 click/keydown 生效路径，行级不再代劳
    expect(onPreview).not.toHaveBeenCalled()
  })
})
