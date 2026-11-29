// @vitest-environment jsdom
/**
 * ForeignLawVerifyCard：外国法条核验（真调后端，真查 BARLC）。
 *
 * 卡片的行为在 2026-11 变过一次：原先预置 3 条写死的泰国法引用（`DEMO_THAI_CITATIONS`），
 * 换个项目就一条都查不了，还会让人误以为系统已经知道该核哪几条。现在引用由律师
 * 录入，所以断言也换成「录入 → 核验 → 出证据」这条真路径：
 *
 * - 空态不给假数据，明确说「还没有录入引用」；
 * - 填了法律名称 + 条款号才能提交，提交后立刻真查；
 * - 一条失败不拖垮其余，失败原因摆在行上；
 * - 查询期间禁用按钮并显示「正在查询…」（接口 6–8 秒，不能让人以为卡死）；
 * - 可移出清单；重复录入同一条不重复入列。
 *
 * 单条结果的所有展示断言在 `CitationRow.dom.test.tsx`（行组件是那里唯一的被测单元）。
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({ verifyThaiLaw: vi.fn() }))

vi.mock('./foreign-law-api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./foreign-law-api')>()
  return { ...actual, verifyThaiLaw: apiMock.verifyThaiLaw }
})

import { ForeignLawVerifyCard } from './ForeignLawVerifyCard'

function okResult(over: Record<string, unknown> = {}) {
  return {
    ok: true,
    law_title: 'Civil and Commercial Code of Thailand',
    section_number: '538',
    section_text: 'Section text from BARLC',
    total_ms: 7000,
    ...over,
  }
}

/** 填一行录入并提交（三个必填项：法律名称 / 条款号；条款与主张可留空） */
function addCitation(section = '538', lawName = '民商法典') {
  fireEvent.change(screen.getByLabelText('法律名称'), { target: { value: lawName } })
  fireEvent.change(screen.getByLabelText('条款号'), { target: { value: section } })
  fireEvent.click(screen.getByRole('button', { name: /核验一条/ }))
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('初始态', () => {
  it('不预置任何引用：明确说「还没有录入引用」，不给看起来像真的假条目', () => {
    render(<ForeignLawVerifyCard />)
    expect(screen.getByText(/还没有引用/)).toBeTruthy()
    expect(screen.getByText(/还没有录入引用/)).toBeTruthy()
    expect(screen.queryByText('已取到原文')).toBeNull()
  })

  it('没填条款号时「核验一条」禁用（不发出必然 422 的请求）', () => {
    render(<ForeignLawVerifyCard />)
    expect((screen.getByRole('button', { name: /核验一条/ }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('还没录引用时「全部重新核验」禁用', () => {
    render(<ForeignLawVerifyCard />)
    expect((screen.getByRole('button', { name: /全部重新核验/ }) as HTMLButtonElement).disabled).toBe(true)
  })
})

describe('录入并核验', () => {
  it('提交后真调接口，行上出现原文与耗时', async () => {
    apiMock.verifyThaiLaw.mockResolvedValue(okResult())
    render(<ForeignLawVerifyCard />)
    addCitation()

    await waitFor(() => expect(screen.getByText('已取到原文')).toBeTruthy())
    expect(apiMock.verifyThaiLaw).toHaveBeenCalledTimes(1)
    expect(apiMock.verifyThaiLaw.mock.calls[0]![0]).toMatchObject({ lawName: '民商法典', section: '538' })
    expect(screen.getByText('Section text from BARLC')).toBeTruthy()
  })

  it('提交后清空录入行，右上计数变「共 1 条」', async () => {
    apiMock.verifyThaiLaw.mockResolvedValue(okResult())
    render(<ForeignLawVerifyCard />)
    addCitation()
    await waitFor(() => expect(screen.getByText(/共 1 条/)).toBeTruthy())
    expect((screen.getByLabelText('条款号') as HTMLInputElement).value).toBe('')
  })

  it('同一条重复录入不重复入列', async () => {
    apiMock.verifyThaiLaw.mockResolvedValue(okResult())
    render(<ForeignLawVerifyCard />)
    addCitation('538')
    await waitFor(() => expect(screen.getByText('已取到原文')).toBeTruthy())
    addCitation('538')
    await waitFor(() => expect(screen.getByText(/共 1 条/)).toBeTruthy())
    expect(apiMock.verifyThaiLaw).toHaveBeenCalledTimes(1)
  })

  it('不同条款各自入列、各自成败（一条失败不拖垮其余）', async () => {
    apiMock.verifyThaiLaw.mockResolvedValueOnce({ ok: false, reason: 'BARLC 未收录该条文' }).mockResolvedValue(okResult())
    render(<ForeignLawVerifyCard />)

    addCitation('538')
    await waitFor(() => expect(screen.getByText('未核验')).toBeTruthy())
    addCitation('546')
    await waitFor(() => expect(screen.getByText('已取到原文')).toBeTruthy())

    expect(screen.getByText('BARLC 未收录该条文')).toBeTruthy()
    expect(screen.getByText('通过 1 / 失败 1 · 共 2 条')).toBeTruthy()
  })

  it('请求抛错时把错误消息摆到行上（不静默吞掉）', async () => {
    apiMock.verifyThaiLaw.mockRejectedValue(new Error('网络中断'))
    render(<ForeignLawVerifyCard />)
    addCitation()
    await waitFor(() => expect(screen.getByText('网络中断')).toBeTruthy())
  })

  it('非 Error 抛出时退化成字符串消息', async () => {
    apiMock.verifyThaiLaw.mockRejectedValue('纯字符串错误')
    render(<ForeignLawVerifyCard />)
    addCitation()
    await waitFor(() => expect(screen.getByText('纯字符串错误')).toBeTruthy())
  })
})

describe('清单操作', () => {
  it('可以移出清单，计数归零后回到空态', async () => {
    apiMock.verifyThaiLaw.mockResolvedValue(okResult())
    render(<ForeignLawVerifyCard />)
    addCitation()
    await waitFor(() => expect(screen.getByText('已取到原文')).toBeTruthy())

    fireEvent.click(screen.getByRole('button', { name: '移出清单' }))
    await waitFor(() => expect(screen.getByText(/还没有引用/)).toBeTruthy())
  })

  it('「全部重新核验」按现有条目重跑', async () => {
    apiMock.verifyThaiLaw.mockResolvedValue(okResult())
    render(<ForeignLawVerifyCard />)
    addCitation('538')
    await waitFor(() => expect(screen.getByText('已取到原文')).toBeTruthy())
    addCitation('546')
    await waitFor(() => expect(apiMock.verifyThaiLaw).toHaveBeenCalledTimes(2))

    fireEvent.click(screen.getByRole('button', { name: /全部重新核验/ }))
    await waitFor(() => expect(apiMock.verifyThaiLaw).toHaveBeenCalledTimes(4))
  })
})

describe('查询中', () => {
  it('按钮禁用并显示「正在查询…」，跑完恢复', async () => {
    let release: (v: unknown) => void = () => {}
    apiMock.verifyThaiLaw.mockImplementation(() => new Promise((r) => (release = r)))
    render(<ForeignLawVerifyCard />)
    addCitation()

    const busy = await screen.findByRole('button', { name: /正在查询…/ })
    expect((busy as HTMLButtonElement).disabled).toBe(true)

    release(okResult())
    await waitFor(() =>
      expect((screen.getByRole('button', { name: /全部重新核验/ }) as HTMLButtonElement).disabled).toBe(false),
    )
  })
})

describe('国家代码', () => {
  it('把 BARLC 的国家代码显示出来（换国家时律师看得到当前口径）', () => {
    render(<ForeignLawVerifyCard />)
    const card = screen.getByText(/还没有引用/).closest('div')!.parentElement!
    expect(within(card).getByText(/LAWCOUNTRYTG/)).toBeTruthy()
  })
})
