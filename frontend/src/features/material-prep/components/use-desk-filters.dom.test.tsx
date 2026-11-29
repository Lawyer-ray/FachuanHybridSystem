// @vitest-environment jsdom
/**
 * `useDeskFilters` 的收件箱档位语义（jsdom）。
 *
 * 这个 hook 是「首屏落在哪一档 + 谁有权改它」的唯一真源，两件事只有在这里
 * 才测得到（纯模块测不到 hook 的两个 setter 分工）：
 *
 * 1. 首次进入 = 邮箱；
 * 2. `setSource`（用户点来源菜单里的档位）会**记住**选择；
 * 3. `overrideSource`（深链接为找目标消息而放开筛选）**不记**偏好——
 *    记了就等于把「进来默认邮箱」废掉，这次会话里永远被钉在「全部」。
 *
 * 同时锁住「未读数取当前档位」：档位变了，取数参数跟着变，未读数才不会拿
 * 一档的数字去配另一档的列表。
 *
 * 另锁「列表 / 卡片形态」的两件分工（与档位同构、同样只有这里测得到）：
 * 切形态要同时写组件 state（触发重渲）**和**模块级偏好（离开再回来仍记住）。
 * 少写后者的话，那个「记住」的模块就成了死代码，而所有别的用例仍然绿。
 */
import { act, renderHook } from '@testing-library/react'
import type { ReactNode } from 'react'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const hookMock = vi.hoisted(() => ({
  useInboxList: vi.fn((_params: unknown) => ({ data: [], isLoading: false, error: null, refetch: vi.fn() })),
}))

vi.mock('../inbox/hooks/use-inbox', () => ({ useInboxList: hookMock.useInboxList }))

import { resolveInitialInboxSource, resetInboxSourcePreference } from '../inbox/default-source'
import { useDeskFilters } from './use-desk-filters'
import { resetViewModePreference, resolveViewMode } from './view-mode-pref'

function wrapper({ children }: { children: ReactNode }) {
  return <MemoryRouter initialEntries={['/material-prep']}>{children}</MemoryRouter>
}

beforeEach(() => {
  hookMock.useInboxList.mockClear()
  resetInboxSourcePreference()
  resetViewModePreference()
})

describe('useDeskFilters：收件箱档位', () => {
  it('首次进入是邮箱，取数也按邮箱拿', () => {
    const { result, unmount } = renderHook(() => useDeskFilters(), { wrapper })
    expect(result.current.source).toBe('imap')
    expect(hookMock.useInboxList).toHaveBeenCalledWith({ source: 'imap', search: '' })
    unmount()
  })

  it('用户点档位：状态与偏好一起更新（离开再回来仍在那一档）', () => {
    const { result, unmount } = renderHook(() => useDeskFilters(), { wrapper })
    act(() => result.current.setSource('court_inbox'))
    expect(result.current.source).toBe('court_inbox')
    expect(resolveInitialInboxSource()).toBe('court_inbox')
    unmount()
  })

  it('程序改档（深链接放开筛选）不写偏好', () => {
    const { result, unmount } = renderHook(() => useDeskFilters(), { wrapper })
    act(() => result.current.overrideSource('all'))
    expect(result.current.source).toBe('all')
    // 关键断言：偏好仍是「邮箱」——否则这次会话里每次回收件箱都被钉在「全部」
    expect(resolveInitialInboxSource()).toBe('imap')
    unmount()
  })

  it('程序改档之后用户自己点一次，才真正记住', () => {
    const { result, unmount } = renderHook(() => useDeskFilters(), { wrapper })
    act(() => result.current.overrideSource('all'))
    act(() => result.current.setSource('court_sms'))
    expect(resolveInitialInboxSource()).toBe('court_sms')
    unmount()
  })
})

describe('useDeskFilters：列表 / 卡片形态', () => {
  it('缺省取该阶段的 STAGE_DEFAULT_VIEW（收件箱是卡片）', () => {
    const { result, unmount } = renderHook(() => useDeskFilters(), { wrapper })
    expect(result.current.viewMode).toBe('grid')
    // 只是读，不该往偏好里写东西
    expect(resolveViewMode('inbox')).toBe('grid')
    unmount()
  })

  it('用户切形态：组件状态与模块级偏好一起更新（离开再回来仍是那一形态）', () => {
    const { result, unmount } = renderHook(() => useDeskFilters(), { wrapper })
    act(() => result.current.setViewMode('list'))
    expect(result.current.viewMode).toBe('list')
    // 关键的下一行：只改 state 不改偏好时，这里会是 'grid'
    expect(resolveViewMode('inbox')).toBe('list')
    unmount()

    // 重新挂载 = 用户离开预处理页再回来（DeskPage 卸载、hook state 清空）
    const again = renderHook(() => useDeskFilters(), { wrapper })
    expect(again.result.current.viewMode).toBe('list')
    again.unmount()
  })
})
