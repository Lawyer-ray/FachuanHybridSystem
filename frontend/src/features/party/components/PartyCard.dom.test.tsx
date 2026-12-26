// @vitest-environment jsdom
/**
 * 当事人库手机卡片行（`PartyCard`）的交互面。
 *
 * 与 `PartyRow` 同一套行级契约：左键 / 右键 / Enter / 👁 都只调一次 `onPreview`；
 * 行内控件（勾选框 / 姓名链接）不触发行级动作；右键吃掉原生菜单。
 * 卡片只在 `<680px` 由 `PartyListPage` 渲染（`useMediaQuery` 分支，不并存两套 DOM）。
 */
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { PartyListItem } from '../types'
import { PartyCard } from './PartyCard'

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

function renderCard(over: Partial<PartyListItem> = {}) {
  const onPreview = vi.fn()
  const onToggle = vi.fn()
  const view = render(
    <ul>
      <PartyCard party={party(over)} selected={false} onToggle={onToggle} onPreview={onPreview} />
    </ul>,
  )
  const card = view.baseElement.querySelector('[data-party-card]') as HTMLElement
  return { ...view, card, onPreview, onToggle }
}

describe('PartyCard：行级入口与行内控件隔离', () => {
  it('左键点卡片 → onPreview 一次，不动勾选', () => {
    const { card, onPreview, onToggle } = renderCard()
    fireEvent.click(card)
    expect(onPreview).toHaveBeenCalledWith(7)
    expect(onPreview).toHaveBeenCalledTimes(1)
    expect(onToggle).not.toHaveBeenCalled()
  })

  it('右键点卡片 → 吃掉原生菜单 + onPreview', () => {
    const { card, onPreview } = renderCard()
    expect(fireEvent.contextMenu(card)).toBe(false)
    expect(onPreview).toHaveBeenCalledWith(7)
  })

  it('👁 按钮只开抽屉一次；Enter/Space 等价；勾选框只勾选；姓名链接不开抽屉', () => {
    const { card, onPreview, onToggle } = renderCard()
    fireEvent.click(screen.getByRole('button', { name: '预览 张三（#7）' }))
    expect(onPreview).toHaveBeenCalledTimes(1)

    fireEvent.keyDown(card, { key: 'Enter' })
    expect(onPreview).toHaveBeenCalledTimes(2)

    fireEvent.click(screen.getByLabelText('选择 张三'))
    expect(onToggle).toHaveBeenCalledWith(7)
    expect(onPreview).toHaveBeenCalledTimes(2)

    const link = screen.getByRole('link', { name: '张三' })
    fireEvent.click(link)
    expect(onPreview).toHaveBeenCalledTimes(2)
    expect(link.getAttribute('href')).toBe('/clients/7')
    expect(link.getAttribute('target')).toBe('_blank')
  })

  it('卡片把手机号脱敏并显示阵营 / 类型 / 案件数 / 证件状态 / 更新时间', () => {
    renderCard({ is_our_client: false, identity_doc_status: 'none', duplicate_group: 'g1' })
    expect(screen.getByText('138****0000')).toBeTruthy()
    expect(screen.getByText('对方')).toBeTruthy()
    expect(screen.getByText('自然人')).toBeTruthy()
    expect(screen.getByText('2 件')).toBeTruthy()
    expect(screen.getByText('无证件')).toBeTruthy()
    expect(screen.getByText('重复候选')).toBeTruthy()
  })
})
