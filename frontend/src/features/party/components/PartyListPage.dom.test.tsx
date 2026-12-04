// @vitest-environment jsdom
/**
 * 当事人库列表页（/parties）渲染单测。
 *
 * mock 边界：`../api`（只留 listParties）与同域的 `PartyCreateDialog`（另一个
 * lane 在建档弹窗，本页只负责把它挂上去）。
 *
 * 覆盖三条主路径：
 * ① 行渲染（姓名走 PartyLink、手机号脱敏、证件状态徽章）+ 列表接口只打一次；
 * ② 搜索框防抖 250ms 后把关键词写进 URL（`q=`）并带进下一次请求；
 * ③ 两种空态文案不能混：「库里没人」vs「筛选没命中」。
 *
 * 为什么盯 URL 而不是盯请求参数：这个页面的筛选真值就在地址栏（可刷新、
 * 可分享、可前进后退），URL 错了请求参数一定跟着错；反过来只看请求参数，
 * 会漏掉「列表已经筛了但地址栏没变」这种最难复现的漂移。
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../api', () => ({ listParties: vi.fn() }))
vi.mock('./PartyCreateDialog', () => ({ PartyCreateDialog: () => null }))

import { listParties } from '../api'
import type { PartyFacets, PartyListItem, PartyListPage as PartyListPageData } from '../types'

import { PartyListPage } from './PartyListPage'

const listPartiesMock = vi.mocked(listParties)

function makeParty(id: number, over: Partial<PartyListItem> = {}): PartyListItem {
  return {
    id,
    name: `当事人 ${id}`,
    phone: '13812345678', // privacy-allow：测试夹具（虚构手机号，非真实当事人）
    client_type: 'natural',
    is_our_client: true,
    id_number: null,
    case_count: 2,
    contract_count: 1,
    identity_doc_status: 'complete',
    duplicate_group: null,
    archived_at: null,
    updated_at: '2026-09-01T09:00:00',
    ...over,
  }
}

function makePage(
  items: PartyListItem[],
  over: { total?: number; facets?: PartyFacets } = {},
): PartyListPageData {
  return {
    items,
    total: over.total ?? items.length,
    page: 1,
    page_size: 20,
    facets: over.facets ?? {
      total: items.length,
      ours: items.length,
      theirs: 0,
      with_cases: 0,
      duplicates: 0,
    },
  }
}

/** 把当前地址的 query 摊到 DOM 上，断言直接读它（不 mock react-router） */
function LocationProbe() {
  const location = useLocation()
  return <span data-testid="search">{location.search}</span>
}

function renderListPage(entry = '/parties') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[entry]}>
        <PartyListPage />
        <LocationProbe />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

function currentQuery(): URLSearchParams {
  return new URLSearchParams(screen.getByTestId('search').textContent ?? '')
}

beforeEach(() => {
  listPartiesMock.mockReset()
})

describe('PartyListPage', () => {
  it('① 渲染行：姓名走 PartyLink、手机号脱敏、证件状态徽章，列表接口只打一次', async () => {
    listPartiesMock.mockResolvedValue(
      makePage([
        makeParty(1, { name: '张三' }),
        makeParty(2, { name: '李四', is_our_client: false, identity_doc_status: 'none' }),
      ]),
    )

    const { baseElement } = renderListPage()

    // 姓名是链接（PartyLink → 新窗口打开 360），不是纯文本
    expect(await screen.findByRole('link', { name: '张三' })).toBeTruthy()
    expect(screen.getByRole('link', { name: '李四' })).toBeTruthy()

    // 脱敏：列表里只露头尾
    expect(screen.getAllByText('138****5678')).toHaveLength(2)

    // 证件状态走 DOC_STATUS 文案
    expect(screen.getByText('齐全')).toBeTruthy()
    expect(screen.getByText('无证件')).toBeTruthy()

    expect(baseElement.querySelectorAll('tbody tr')).toHaveLength(2)
    expect(listPartiesMock).toHaveBeenCalledTimes(1)
    expect(listPartiesMock).toHaveBeenCalledWith(
      expect.objectContaining({ keyword: '', page: 1 }),
      expect.anything(),
    )
  })

  it('② 输入搜索后防抖写进 URL 的 q=，并带进下一次请求', async () => {
    listPartiesMock.mockResolvedValue(makePage([makeParty(1, { name: '张三' })]))

    renderListPage()
    await screen.findByRole('link', { name: '张三' })

    fireEvent.change(screen.getByPlaceholderText('搜索姓名 / 电话 / 证件号'), {
      target: { value: '张三' },
    })

    // 250ms 防抖之后才落 URL
    await waitFor(() => expect(currentQuery().get('q')).toBe('张三'))
    await waitFor(() =>
      expect(listPartiesMock).toHaveBeenLastCalledWith(
        expect.objectContaining({ keyword: '张三', page: 1 }),
        expect.anything(),
      ),
    )
  })

  it('③ 空态分两种：库里没人 / 筛选没命中', async () => {
    listPartiesMock.mockResolvedValue(
      makePage([], { facets: { total: 0, ours: 0, theirs: 0, with_cases: 0, duplicates: 0 } }),
    )
    const first = renderListPage()
    expect(await screen.findByText('当事人库里还没有人')).toBeTruthy()
    first.unmount()

    // 全库确有 7 个人，只是这次筛选一条都没命中——不能报「库里没人」
    listPartiesMock.mockResolvedValue(
      makePage([], { facets: { total: 7, ours: 5, theirs: 2, with_cases: 3, duplicates: 1 } }),
    )
    renderListPage('/parties?q=李四')
    expect(await screen.findByText('没有匹配的当事人')).toBeTruthy()
    expect(screen.getByText('清除筛选')).toBeTruthy()
  })
})
