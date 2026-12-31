// @vitest-environment jsdom
/**
 * components/ui/dropdown-menu 单测（jsdom）—— 回归顶栏「＋ 新建」下拉打开时页面横移。
 *
 * 根因：Radix DropdownMenu 默认 modal=true → react-remove-scroll 在菜单打开瞬间给
 * body 设 `data-scroll-locked` + `overflow: hidden` + `margin-right: 15px`（补偿滚动条
 * 宽度）；滚动条消失后视口可用宽度变大，fixed 顶栏与整页一起横移 10~15px。
 * 共享封装把 Root 默认改成 `modal={false}`，菜单仍能正常打开 / 点外关闭 / Esc 关闭，
 * 且调用方显式传 `modal` 仍可覆盖。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from './dropdown-menu'

function renderMenu(props: { modal?: boolean } = {}) {
  return render(
    <div>
      <button type="button">页面背景</button>
      <DropdownMenu {...props}>
        <DropdownMenuTrigger asChild>
          <button type="button" aria-label="新建">
            新建
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent>
          <DropdownMenuItem>新建项目</DropdownMenuItem>
          <DropdownMenuItem>新建当事人</DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </div>,
  )
}

function openMenu() {
  fireEvent.pointerDown(screen.getByRole('button', { name: '新建' }), { button: 0, ctrlKey: false })
}

describe('DropdownMenu 默认非模态（不锁 body 滚动，避免顶栏横移）', () => {
  it('打开菜单：不设置 data-scroll-locked / overflow:hidden / margin-right 补偿', async () => {
    renderMenu()
    openMenu()
    expect(await screen.findByRole('menuitem', { name: '新建项目' })).toBeTruthy()
    expect(document.body.hasAttribute('data-scroll-locked')).toBe(false)
    expect(document.body.style.overflow).toBe('')
    expect(document.body.style.marginRight).toBe('')
  })

  it('默认非模态下交互仍完整：点菜单项回调、Esc 关闭', async () => {
    let picked = false
    render(
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button type="button" aria-label="新建">
            新建
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent>
          <DropdownMenuItem onSelect={() => (picked = true)}>新建项目</DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>,
    )
    openMenu()
    expect(await screen.findByRole('menuitem', { name: '新建项目' })).toBeTruthy()
    expect(document.body.hasAttribute('data-scroll-locked')).toBe(false)

    // Esc 仍能关闭（non-modal 只去掉滚动锁/inert，DismissableLayer 照常工作）
    fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' })
    await screen.findByRole('button', { name: '新建' })
    await waitFor(() => expect(screen.queryByRole('menuitem', { name: '新建项目' })).toBeNull())
    expect(picked).toBe(false)

    // 重新打开后点菜单项：回调触发、菜单收起
    openMenu()
    fireEvent.click(await screen.findByRole('menuitem', { name: '新建项目' }))
    expect(picked).toBe(true)
  })

  it('调用方显式传 modal={true} 仍可覆盖（保留 Radix 模态滚动锁）', async () => {
    renderMenu({ modal: true })
    openMenu()
    expect(await screen.findByRole('menuitem', { name: '新建项目' })).toBeTruthy()
    expect(document.body.hasAttribute('data-scroll-locked')).toBe(true)
  })
})
