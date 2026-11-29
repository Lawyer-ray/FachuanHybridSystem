// @vitest-environment jsdom
/**
 * 关联前序案件：钉的是**候选集与发出去的值**。
 *
 * 三件事容易错，且错了都不报错：
 * - 自己出现在候选里（选中后后端 400「不能把案件自己设为前序案件」）；
 * - 自己的下游出现在候选里（选中后成环，后端 400）；
 * - 「不关联」发的是 undefined 而不是 null（后端 `exclude_unset`：不传 = 不动，
 *   于是「解除关联」点了等于没点）。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({ setPreviousCase: vi.fn() }))
vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  ...api,
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

import type { DealCase } from '../../types'

import { LinkPreviousCaseDialog } from './LinkPreviousCaseDialog'

function makeCase(over: Partial<DealCase> = {}): DealCase {
  return {
    id: 1,
    name: '案件',
    proc: '一审',
    prev: null,
    groupKey: '',
    groupName: '',
    ref: '',
    numbers: [],
    st: '在办',
    done: false,
    auth: '',
    auths: [],
    cause: '',
    target: null,
    preserv: null,
    from: '',
    partyRows: [],
    parties: [],
    logs: [],
    logReminders: [],
    contacts: [],
    ...over,
  }
}

/** 一审 → 二审（已串）；另有两条独立的一审（平行线） */
const FIRST = makeCase({ id: 1, name: '某甲诉某公司的第一审', proc: '一审', done: true })
const SECOND = makeCase({ id: 2, name: '某甲诉某公司的第二审', proc: '二审', prev: 1 })
const SIBLING = makeCase({ id: 3, name: '某乙诉某公司的第一审', proc: '一审' })
const ALL = [FIRST, SECOND, SIBLING]

function setup(cases = ALL, current: DealCase | null = SIBLING) {
  const onSaved = vi.fn()
  const onClose = vi.fn()
  render(<LinkPreviousCaseDialog open current={current} cases={cases} onClose={onClose} onSaved={onSaved} />)
  return { onSaved, onClose }
}

beforeEach(() => {
  vi.clearAllMocks()
  api.setPreviousCase.mockResolvedValue(undefined)
})

describe('LinkPreviousCaseDialog', () => {
  it('候选里没有自己', () => {
    setup(ALL, SECOND)
    expect(screen.getByText(FIRST.name)).toBeTruthy()
    expect(screen.queryByText(SECOND.name)).toBeNull()
  })

  it('候选里没有自己的下游（选中就成环）', () => {
    // 一审的上游：把上游接到自己的下游上 = 环，所以二审不能出现在候选里
    setup(ALL, FIRST)
    expect(screen.queryByText(SECOND.name)).toBeNull()
    expect(screen.getByText(SIBLING.name)).toBeTruthy()
  })

  it('默认选中当前已关联的那一条；不选（不关联）时保存发 null', async () => {
    const { onSaved, onClose } = setup(ALL, SECOND)
    // 已关联一审，所以「保存」一开始是禁用的（没改动）
    expect((screen.getByRole('button', { name: '保存' }) as HTMLButtonElement).disabled).toBe(true)

    fireEvent.click(screen.getByText('不关联（独立的一条程序线）'))
    fireEvent.click(screen.getByRole('button', { name: '保存' }))

    await waitFor(() => expect(api.setPreviousCase).toHaveBeenCalledWith(2, null))
    expect(onSaved).toHaveBeenCalled()
    expect(onClose).toHaveBeenCalled()
  })

  it('选中兄弟案件 → 发它的 id（261 那种平行线就是靠这一步接上的）', async () => {
    const { onSaved } = setup(ALL, makeCase({ id: 3, name: '某乙诉某公司的第一审', proc: '一审' }))
    fireEvent.click(screen.getByText(FIRST.name))
    fireEvent.click(screen.getByRole('button', { name: '保存' }))

    await waitFor(() => expect(api.setPreviousCase).toHaveBeenCalledWith(3, 1))
    expect(onSaved).toHaveBeenCalled()
  })

  it('后端拒绝原样展示（如「前序案件会形成环」），弹窗不关', async () => {
    api.setPreviousCase.mockRejectedValueOnce(new Error('前序案件会形成环'))
    const { onClose } = setup()
    fireEvent.click(screen.getByText(FIRST.name))
    fireEvent.click(screen.getByRole('button', { name: '保存' }))

    expect(await screen.findByText(/会形成环/)).toBeTruthy()
    expect(onClose).not.toHaveBeenCalled()
  })

  it('本委托下没有候选时给出说明，而不是一个空列表', () => {
    setup([SIBLING], SIBLING)
    expect(screen.getByText(/没有可以当它前序的案件/)).toBeTruthy()
  })
})
