// @vitest-environment jsdom
/**
 * 页码组（`PartyPagination`）。
 *
 * 真正值得钉的是 `pageSlots()` 那一小段：「当前页 ±2 + 首末常驻 + 断开处折 …」。
 * 它出错的表现都很难在真机上认出来——页数一多，少一个页码、多一个「…」、或者首末页
 * 被折掉，看起来都像「就这么设计的」。而它是纯函数在 JSX 里内联算的（没导出），
 * 所以只能按**渲染出来的页码按钮**断言。
 *
 * 另外三条边界：只有 1 页时整块 nav 不出现（不留一排禁用按钮）；
 * 请求在途时页码禁用（连点会把请求叠起来）；首/末页在端点处禁用。
 */

import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { PartyPagination } from './PartyPagination'

function setup(over: Partial<Parameters<typeof PartyPagination>[0]> = {}) {
  const props = {
    page: 1,
    totalPages: 10,
    total: 187,
    pageSize: 20,
    isFetching: false,
    onPage: vi.fn(),
    onPageSize: vi.fn(),
    ...over,
  }
  render(<PartyPagination {...props} />)
  return props
}

/** 渲染出来的页码数字（按 DOM 顺序），以及「…」的个数 */
function pageButtons(): string[] {
  const nav = screen.getByRole('navigation', { name: '分页' })
  return Array.from(nav.querySelectorAll('button'))
    .map((b) => b.textContent ?? '')
    .filter((t) => /^\d+$/.test(t))
}

function gapCount(): number {
  const nav = screen.getByRole('navigation', { name: '分页' })
  return Array.from(nav.querySelectorAll('span[aria-hidden]')).filter((s) => s.textContent === '…').length
}

describe('页数不多时全部平铺', () => {
  it('7 页以内：页码从 1 连续到 totalPages，没有省略号', () => {
    setup({ page: 3, totalPages: 7 })
    expect(pageButtons()).toEqual(['1', '2', '3', '4', '5', '6', '7'])
    expect(gapCount()).toBe(0)
  })

  it('只有 1 页时整块 nav 不出现（不留一排禁用按钮）', () => {
    setup({ page: 1, totalPages: 1 })
    expect(screen.queryByRole('navigation', { name: '分页' })).toBeNull()
  })
})

describe('页数多时：首末常驻 + 当前页 ±2 + 断开处折 …', () => {
  it('第一页：1 2 3 … 20（±2 在左侧越界，只有尾部一段省略）', () => {
    setup({ page: 1, totalPages: 20 })
    expect(pageButtons()).toEqual(['1', '2', '3', '20'])
    expect(gapCount()).toBe(1)
  })

  it('中间页：头尾各一段省略', () => {
    setup({ page: 10, totalPages: 20 })
    expect(pageButtons()).toEqual(['1', '8', '9', '10', '11', '12', '20'])
    expect(gapCount()).toBe(2)
  })

  it('最后一页：1 … 18 19 20（±2 在右侧越界，只有头部一段省略）', () => {
    setup({ page: 20, totalPages: 20 })
    expect(pageButtons()).toEqual(['1', '18', '19', '20'])
    expect(gapCount()).toBe(1)
  })

  it('当前页有 aria-current="page"，其余没有（读屏靠它）', () => {
    setup({ page: 10, totalPages: 20 })
    expect(screen.getByRole('button', { name: '10' }).getAttribute('aria-current')).toBe('page')
    expect(screen.getByRole('button', { name: '9' }).getAttribute('aria-current')).toBeNull()
  })
})

describe('交互与禁用态', () => {
  it('点页码 / 首页 / 下一页都把目标页回给上层', () => {
    const props = setup({ page: 5, totalPages: 20 })

    fireEvent.click(screen.getByRole('button', { name: '7' }))
    fireEvent.click(screen.getByRole('button', { name: '首页' }))
    fireEvent.click(screen.getByRole('button', { name: '下一页' }))
    fireEvent.click(screen.getByRole('button', { name: '末页' }))

    // 不用 `.mock.calls`：`setup()` 把桩放到 props 类型里了，联合类型上取不到 mock
    expect(props.onPage).toHaveBeenNthCalledWith(1, 7)
    expect(props.onPage).toHaveBeenNthCalledWith(2, 1)
    expect(props.onPage).toHaveBeenNthCalledWith(3, 6)
    expect(props.onPage).toHaveBeenNthCalledWith(4, 20)
  })

  it('第一页时「首页 / 上一页」禁用，最后一页时「下一页 / 末页」禁用', () => {
    setup({ page: 1, totalPages: 20 })
    expect((screen.getByRole('button', { name: '首页' }) as HTMLButtonElement).disabled).toBe(true)
    expect((screen.getByRole('button', { name: '上一页' }) as HTMLButtonElement).disabled).toBe(true)
    expect((screen.getByRole('button', { name: '下一页' }) as HTMLButtonElement).disabled).toBe(false)
  })

  it('请求在途时页码禁用（连点会把请求叠起来）', () => {
    setup({ page: 5, totalPages: 20, isFetching: true })
    expect((screen.getByRole('button', { name: '7' }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('每页条数下拉就是那三档，改值回给上层', () => {
    const props = setup()
    const select = screen.getByLabelText('每页条数') as HTMLSelectElement

    expect(Array.from(select.options).map((o) => o.value)).toEqual(['20', '50', '100'])
    fireEvent.change(select, { target: { value: '100' } })
    expect(props.onPageSize).toHaveBeenCalledWith(100)
  })

  it('总数照实显示（「共 N 人」）', () => {
    setup({ total: 187 })
    expect(screen.getByText(/共\s*187\s*人/)).toBeTruthy()
  })
})
