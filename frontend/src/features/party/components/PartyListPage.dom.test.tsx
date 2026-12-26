// @vitest-environment jsdom
/**
 * 当事人库列表页（/clients）渲染单测。
 *
 * mock 边界：`../api`。列表接口必桩；**详情/关联/改档也要桩**——本页挂着一个速览抽屉
 * （`PartyPreviewSheet` → `usePartyDetail`），一旦有人点行/右键/👁，抽屉就会要这几把
 * 接口。只替换 `listParties` 的老写法会让「误触行级动作」变成 `getParty is not a function`。
 *
 * 建档弹窗不在本页——入口已统一到顶部「＋ 新建」菜单（见 `PartyListPage.tsx` 头部注释）。
 *
 * 覆盖三条主路径：
 * ① 行渲染（姓名走 PartyLink、手机号脱敏、证件状态徽章）+ 列表接口只打一次；
 * ② 搜索框防抖 250ms 后把关键词写进 URL（`q=`）并带进下一次请求；
 * ③ 两种空态文案不能混：「库里没人」vs「筛选没命中」。
 * 另加一组「排序 / 分页」：表头排序（含 aria-sort 与回落默认）、每页条数、
 * 页码组与越界回夹——这几项的真值同样只能在 URL 上看。
 *
 * 为什么盯 URL 而不是盯请求参数：这个页面的筛选真值就在地址栏（可刷新、
 * 可分享、可前进后退），URL 错了请求参数一定跟着错；反过来只看请求参数，
 * 会漏掉「列表已经筛了但地址栏没变」这种最难复现的漂移。
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('sonner', () => ({
  toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() },
}))

const apiMock = vi.hoisted(() => ({
  listParties: vi.fn(),
  getParty: vi.fn(),
  getPartyRelations: vi.fn(),
  updateParty: vi.fn(),
  getPartyHistory: vi.fn(),
}))

vi.mock('../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../api')>()),
  ...apiMock,
  // `clientApi` 也桩掉：漏桩时 ky 会真的发请求，jsdom 里只表现为一条难读的网络错误
  clientApi: { get: vi.fn(), put: vi.fn(), post: vi.fn(), delete: vi.fn() },
}))

import { toast } from 'sonner'

import { listParties } from '../api'
import type { PartyDetail, PartyRelations } from '../types'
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

const PARTY: PartyDetail = {
  id: 1,
  name: '张三',
  phone: '13812345678', // privacy-allow：测试夹具（虚构手机号）
  address: '',
  client_type: 'natural',
  client_type_label: '自然人',
  id_number: null,
  legal_representative: '',
  legal_representative_id_number: '',
  is_our_client: true,
  identity_docs: [],
  identity_doc_status: 'complete',
  case_count: 2,
  contract_count: 1,
  created_at: '2026-09-01T09:00:00',
  updated_at: '2026-09-01T09:00:00',
}

const RELATIONS: PartyRelations = {
  cases: [],
  contracts: [],
  supplementary_agreements: [],
  gsxt_tasks: [],
  property_clues: [],
  deletable: true,
  blockers: [],
}

function renderListPage(entry = '/clients') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[entry]}>
        <PartyListPage />
        <LocationProbe />
        {/* 抽屉里「打开 360 →」走站内跳转：给个落点，断言真的换了页 */}
        <Routes>
          <Route path="/clients/:id" element={<div>party-360-page</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

/**
 * 行级入口：👁 的可访问名是「预览 <姓名>（#<id>）」——编号是刻意的，当事人库把同名
 * 当常态，只写姓名时两行同名会让读屏与 `getByRole` 都分不清。
 */
function eyeButton(name: string) {
  return screen.getByRole('button', { name: new RegExp(`^预览 ${name}（#\\d+）$`) })
}
function rowOf(name: string) {
  const link = screen.getByRole('link', { name })
  return link.closest('tr') as HTMLTableRowElement
}

function currentQuery(): URLSearchParams {
  return new URLSearchParams(screen.getByTestId('search').textContent ?? '')
}

beforeEach(() => {
  vi.clearAllMocks()
  apiMock.getParty.mockResolvedValue(PARTY)
  apiMock.getPartyRelations.mockResolvedValue(RELATIONS)
  apiMock.getPartyHistory.mockResolvedValue({ items: [], total: 0 })
  apiMock.updateParty.mockImplementation(async (_id, patch) => ({ ...PARTY, ...patch }) as PartyDetail)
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
    // 文案后面还带一句「入口在顶部菜单」的指路，所以按前缀匹配
    expect(await screen.findByText(/当事人库里还没有人/)).toBeTruthy()
    first.unmount()

    // 全库确有 7 个人，只是这次筛选一条都没命中——不能报「库里没人」
    listPartiesMock.mockResolvedValue(
      makePage([], { facets: { total: 7, ours: 5, theirs: 2, with_cases: 3, duplicates: 1 } }),
    )
    renderListPage('/clients?q=李四')
    expect(await screen.findByText('没有匹配的当事人')).toBeTruthy()
    expect(screen.getByText('清除筛选')).toBeTruthy()
  })
})

describe('PartyListPage · 排序与分页', () => {
  // gotoPage 翻完页会 window.scrollTo 回顶；jsdom 没实现它，不桩会在输出里刷
  // “Not implemented: window.scrollTo”（不影响断言，但会淹没真正的报错）
  beforeEach(() => {
    vi.stubGlobal('scrollTo', vi.fn())
  })
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('表头排序：点「姓名」写 sort=name_asc，再点回落默认序（白名单里没有 name_desc）', async () => {
    listPartiesMock.mockResolvedValue(makePage([makeParty(1, { name: '张三' })]))

    renderListPage()
    await screen.findByRole('link', { name: '张三' })

    // 默认序：最近更新在前
    expect(screen.getByRole('columnheader', { name: '更新' }).getAttribute('aria-sort')).toBe('descending')
    expect(screen.getByRole('columnheader', { name: '姓名' }).getAttribute('aria-sort')).toBe('none')

    fireEvent.click(screen.getByRole('button', { name: '姓名' }))
    await waitFor(() => expect(currentQuery().get('sort')).toBe('name_asc'))
    expect(screen.getByRole('columnheader', { name: '姓名' }).getAttribute('aria-sort')).toBe('ascending')
    await waitFor(() =>
      expect(listPartiesMock).toHaveBeenLastCalledWith(
        expect.objectContaining({ sort: 'name_asc', page: 1 }),
        expect.anything(),
      ),
    )

    fireEvent.click(screen.getByRole('button', { name: '姓名' }))
    await waitFor(() => expect(currentQuery().get('sort')).toBeNull())
    expect(screen.getByRole('columnheader', { name: '姓名' }).getAttribute('aria-sort')).toBe('none')
  })

  it('每页条数：选 100 写进 ?size= 并回第 1 页', async () => {
    listPartiesMock.mockResolvedValue(makePage([makeParty(1, { name: '张三' })], { total: 40 }))
    renderListPage('/clients?page=2')
    await screen.findByRole('link', { name: '张三' })
    await waitFor(() => expect(currentQuery().get('page')).toBe('2'))

    fireEvent.change(screen.getByRole('combobox', { name: '每页条数' }), { target: { value: '100' } })

    await waitFor(() => expect(currentQuery().get('size')).toBe('100'))
    // 换了每页条数还停在第 2 页，会看到「第 2 页只剩半页」——setFilter 一律回第 1 页
    expect(currentQuery().get('page')).toBeNull()
    await waitFor(() =>
      expect(listPartiesMock).toHaveBeenLastCalledWith(
        expect.objectContaining({ pageSize: 100, page: 1 }),
        expect.anything(),
      ),
    )
  })

  it('页码组：当前页前后各 2 + 首末页，断开处折 …，可跳末页；共 N 人', async () => {
    listPartiesMock.mockResolvedValue(
      makePage([makeParty(1, { name: '张三' })], {
        total: 250,
        facets: { total: 250, ours: 250, theirs: 0, with_cases: 0, duplicates: 0 },
      }),
    )
    renderListPage()
    await screen.findByRole('link', { name: '张三' })

    // 250 人 / 每页 20 = 13 页；第 1 页时页码组是 1 2 3 … 13
    expect(screen.getByRole('button', { name: '3' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: '4' })).toBeNull()
    expect(screen.getByRole('button', { name: '13' })).toBeTruthy()
    expect(screen.getByText('共 250 人')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '末页' }))
    await waitFor(() => expect(currentQuery().get('page')).toBe('13'))
  })

  it('页码越界回夹：?page=9 但只有 2 页时写回最后一页', async () => {
    listPartiesMock.mockResolvedValue(makePage([makeParty(1, { name: '张三' })], { total: 40 }))
    renderListPage('/clients?page=9')
    await screen.findByRole('link', { name: '张三' })

    await waitFor(() => expect(currentQuery().get('page')).toBe('2'))
    await waitFor(() =>
      expect(listPartiesMock).toHaveBeenLastCalledWith(
        expect.objectContaining({ page: 2 }),
        expect.anything(),
      ),
    )
  })
})

describe('PartyListPage · 行速览抽屉', () => {
  it('三条入口（👁 / 左键行 / 右键行 / Enter）打开的是同一个抽屉，且不重拉列表', async () => {
    listPartiesMock.mockResolvedValue(makePage([makeParty(1, { name: '张三' })]))
    renderListPage()
    await screen.findByRole('link', { name: '张三' })

    fireEvent.click(eyeButton('张三'))
    expect(await screen.findByRole('dialog', { name: '张三' })).toBeTruthy()
    // 抽屉用的是详情接口，不是重拉列表
    expect(listPartiesMock).toHaveBeenCalledTimes(1)
    expect(apiMock.getParty).toHaveBeenCalledWith(1, expect.anything())

    // 关掉再来一次：右键与 Enter 也必须打出同一个抽屉
    fireEvent.click(screen.getByRole('button', { name: '关闭' }))
    await waitFor(() => expect(document.querySelector('[role="dialog"]')).toBeNull())

    expect(fireEvent.contextMenu(rowOf('张三'))).toBe(false)
    expect(await screen.findByRole('dialog', { name: '张三' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '关闭' }))
    await waitFor(() => expect(document.querySelector('[role="dialog"]')).toBeNull())

    fireEvent.keyDown(rowOf('张三'), { key: 'Enter' })
    expect(await screen.findByRole('dialog', { name: '张三' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '关闭' }))
    await waitFor(() => expect(document.querySelector('[role="dialog"]')).toBeNull())

    // 第四条：左键点行（不是点姓名链接）也开同一个抽屉
    fireEvent.click(rowOf('张三'))
    expect(await screen.findByRole('dialog', { name: '张三' })).toBeTruthy()
  })

  it('抽屉里是真人真关联：空关联时说清「还没有关联项目」', async () => {
    listPartiesMock.mockResolvedValue(makePage([makeParty(1, { name: '张三' })]))
    renderListPage()
    await screen.findByRole('link', { name: '张三' })

    fireEvent.click(eyeButton('张三'))
    expect(await screen.findByText('这个当事人还没有关联项目')).toBeTruthy()
  })

  it('开关抽屉不动机址栏：筛选与页码原样保留', async () => {
    // total 要真的跨两页：否则 `page=2` 会被 usePartyList 的越界回夹收回第 1 页，
    // 变得分不清是谁改了地址栏（回夹有自己的用例，见下面「排序与分页」）
    listPartiesMock.mockResolvedValue(makePage([makeParty(1, { name: '张三' })], { total: 40 }))
    renderListPage('/clients?q=张三&page=2')
    await screen.findByRole('link', { name: '张三' })
    const before = currentQuery().toString()

    fireEvent.click(eyeButton('张三'))
    await screen.findByRole('dialog', { name: '张三' })
    fireEvent.click(screen.getByRole('button', { name: '关闭' }))

    await waitFor(() => expect(document.querySelector('[role="dialog"]')).toBeNull())
    expect(currentQuery().toString()).toBe(before)
  })

  it('抽屉里改档保存后：列表按同一筛选重取一次', async () => {
    listPartiesMock.mockResolvedValue(makePage([makeParty(1, { name: '张三' })]))
    renderListPage('/clients?q=张三')
    await screen.findByRole('link', { name: '张三' })

    fireEvent.click(eyeButton('张三'))
    await screen.findByRole('dialog', { name: '张三' })
    fireEvent.click(screen.getByRole('button', { name: '编辑' }))
    fireEvent.change(await screen.findByDisplayValue('13812345678'), {  // privacy-allow：虚构手机号（与夹具同一个假号）
      target: { value: '13900139000' }, // privacy-allow
    })
    fireEvent.click(screen.getByRole('button', { name: '保存' }))

    await waitFor(() => expect(apiMock.updateParty).toHaveBeenCalledTimes(1))
    expect(toast.success).toHaveBeenCalledWith('档案已保存')
    // ['party','list'] 前缀失效 → 列表按当前筛选再取一次
    await waitFor(() => expect(listPartiesMock).toHaveBeenCalledTimes(2))
    expect(listPartiesMock).toHaveBeenLastCalledWith(
      expect.objectContaining({ keyword: '张三', page: 1 }),
      expect.anything(),
    )
  })

  it('关闭后焦点回到打开抽屉的那颗 👁（模态焦点恢复）', async () => {
    listPartiesMock.mockResolvedValue(makePage([makeParty(1, { name: '张三' })]))
    renderListPage()
    await screen.findByRole('link', { name: '张三' })

    const eye = eyeButton('张三')
    eye.focus()
    fireEvent.click(eye)
    await screen.findByRole('dialog', { name: '张三' })

    fireEvent.keyDown(document, { key: 'Escape' })
    await waitFor(() => expect(document.querySelector('[role="dialog"]')).toBeNull())
    await waitFor(() => expect(document.activeElement).toBe(eye))
  })

  it('「打开 360 →」同窗跳转，抽屉随之关闭', async () => {
    listPartiesMock.mockResolvedValue(makePage([makeParty(1, { name: '张三' })]))
    renderListPage()
    await screen.findByRole('link', { name: '张三' })

    fireEvent.click(eyeButton('张三'))
    await screen.findByRole('dialog', { name: '张三' })
    fireEvent.click(screen.getByRole('button', { name: /打开 360/ }))

    expect(await screen.findByText('party-360-page')).toBeTruthy()
    await waitFor(() => expect(document.querySelector('[role="dialog"]')).toBeNull())
  })
})

describe('PartyListPage · 手机卡片排序下拉', () => {
  it('窄屏（matchMedia 命中）渲染卡片 + 排序下拉；选「姓名 A→Z」写 sort=name_asc（与表头排序同源）', async () => {
    const prev = window.matchMedia
    window.matchMedia = vi.fn((q: string) => ({
      matches: q.includes('679.98px'),
      media: q,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })) as unknown as typeof window.matchMedia
    try {
      listPartiesMock.mockResolvedValue(makePage([makeParty(1, { name: '张三' })]))
      renderListPage('/clients')
      await screen.findByRole('link', { name: '张三' })
      expect(document.querySelector('[data-party-card]')).toBeTruthy()
      expect(document.querySelector('table')).toBeNull()
      const sel = screen.getByRole('combobox', { name: '排序方式' }) as HTMLSelectElement
      expect(sel.value).toBe('updated_desc')
      fireEvent.change(sel, { target: { value: 'name_asc' } })
      await waitFor(() => expect(currentQuery().get('sort')).toBe('name_asc'))
    } finally {
      window.matchMedia = prev
    }
  })
})
