// @vitest-environment jsdom
/**
 * 首页小组件测试：CardHead 与 ToolDock。
 *
 * ToolDock 的工具卡各自连后端，这里整域 mock 掉，只验证工具坞的结构
 * （四张卡都在——要素式转换与 DOC 转 DOCX 已合并成一张 DocToolCard）与全局拖放拦截
 * （不接卡的角落拖文件不应跳走整页）。
 */
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'

vi.mock('./tools/CourtSmsCard', () => ({ CourtSmsCard: () => <div>法院短信卡</div> }))
vi.mock('./tools/DocToolCard', () => ({ DocToolCard: () => <div>文书转换合并卡</div> }))
vi.mock('./tools/DocParseCard', () => ({ DocParseCard: () => <div>文档解析卡</div> }))
// 续封申请书卡自己带 react-query 与上传流程，同样整域 mock 掉，只验工具坞结构
vi.mock('./tools/RenewalCard', () => ({ RenewalCard: () => <div>续封申请书卡</div> }))

import { CardHead } from '@/components/shared/CardHead'
import { ToolDock } from './ToolDock'

function renderDock(props?: { showAllLink?: boolean }) {
  return render(
    <MemoryRouter>
      <ToolDock {...props} />
    </MemoryRouter>,
  )
}

describe('CardHead', () => {
  it('渲染标题与计数丸', () => {
    const { container } = render(<CardHead title="今日" count="3 件待办" />)
    expect(screen.getByText('今日')).toBeTruthy()
    expect(screen.getByText('3 件待办')).toBeTruthy()
    container.remove()
  })
})

describe('ToolDock', () => {
  it('四张工具卡全部渲染（要素式 / DOC 转 DOCX 合成一张）', () => {
    const { container } = renderDock()
    expect(screen.getByText('法院短信卡')).toBeTruthy()
    expect(screen.getByText('文书转换合并卡')).toBeTruthy()
    expect(screen.getByText('文档解析卡')).toBeTruthy()
    expect(screen.getByText('续封申请书卡')).toBeTruthy()
    expect(screen.getByText('快捷工具')).toBeTruthy()
    // 合并后再没有独立的两张转换卡
    expect(screen.queryByText('要素式转换卡')).toBeNull()
    expect(screen.queryByText('DOC转DOCX卡')).toBeNull()
    container.remove()
  })

  it('默认不渲染「全部工具 →」入口（/tools 页不重复自跳转）', () => {
    const { unmount } = renderDock()
    expect(screen.queryByRole('link', { name: '全部工具 →' })).toBeNull()
    unmount()
  })

  it('首页传 showAllLink 时显示「全部工具 →」入口并指向 /tools', () => {
    const { unmount } = renderDock({ showAllLink: true })
    const link = screen.getByRole('link', { name: '全部工具 →' })
    expect(link.getAttribute('href')).toBe('/tools')
    unmount()
  })

  it('拖放文件时拦截浏览器默认行为（避免整页跳转）', () => {
    const { unmount } = renderDock()

    const dragOver = new Event('dragover', { cancelable: true })
    Object.defineProperty(dragOver, 'dataTransfer', { value: { types: ['Files'] } })
    window.dispatchEvent(dragOver)
    expect(dragOver.defaultPrevented).toBe(true)

    const drop = new Event('drop', { cancelable: true })
    Object.defineProperty(drop, 'dataTransfer', { value: { types: ['Files'] } })
    window.dispatchEvent(drop)
    expect(drop.defaultPrevented).toBe(true)

    unmount()
  })

  it('非文件拖放不拦截（保留文本拖选等原生行为）', () => {
    const { unmount } = renderDock()

    const dragOver = new Event('dragover', { cancelable: true })
    Object.defineProperty(dragOver, 'dataTransfer', { value: { types: ['text/plain'] } })
    window.dispatchEvent(dragOver)
    expect(dragOver.defaultPrevented).toBe(false)

    unmount()
  })

  it('卸载后移除全局监听器', () => {
    const { unmount } = renderDock()
    unmount()

    const drop = new Event('drop', { cancelable: true })
    Object.defineProperty(drop, 'dataTransfer', { value: { types: ['Files'] } })
    window.dispatchEvent(drop)
    expect(drop.defaultPrevented).toBe(false)
  })
})
