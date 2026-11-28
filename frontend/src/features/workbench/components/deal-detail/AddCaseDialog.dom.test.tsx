// @vitest-environment jsdom
/**
 * 新建下一程序案件：钉的是**发给后端的东西**，因为这条链路的三个坑都在请求里：
 * - `contract_id` 必须带（不带就挂空合同，项目页看不见，且不报错）；
 * - `current_stage` 必须属于合同的代理阶段（后端按合同校验，不在集合里 400）；
 * - 法院不是案件上的标量，要走 `supervising_authorities` 子表才有 `c.auth`。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({ createCaseUnderContract: vi.fn() }))
vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  ...api,
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

import { AddCaseDialog } from './AddCaseDialog'

// 虚构主体：这里只验证「默认值怎么回填、怎么发出去」，不依赖任何真实当事人
const DEFAULTS = {
  name: '张某诉某公司买卖合同纠纷',
  cause: '买卖合同纠纷',
  amount: '161762',
  court: '某某人民法院',
}

function setup(over: Partial<Parameters<typeof AddCaseDialog>[0]> = {}) {
  const onSaved = vi.fn()
  const onClose = vi.fn()
  render(
    <AddCaseDialog
      open
      contractId={448}
      stage="执行"
      stageCode="enforcement"
      caseType="civil"
      defaults={DEFAULTS}
      source={{ caseId: 12, count: 1, stage: '二审' }}
      onClose={onClose}
      onSaved={onSaved}
      {...over}
    />,
  )
  return { onSaved, onClose }
}

beforeEach(() => {
  vi.clearAllMocks()
  api.createCaseUnderContract.mockResolvedValue({ id: 99, name: DEFAULTS.name })
})

describe('AddCaseDialog', () => {
  it('默认值来自上一个程序，律师确认即可提交', () => {
    setup()
    expect((screen.getByLabelText('案件名称') as HTMLInputElement).value).toBe(DEFAULTS.name)
    expect((screen.getByLabelText('案由') as HTMLInputElement).value).toBe(DEFAULTS.cause)
    expect((screen.getByLabelText('标的额') as HTMLInputElement).value).toBe('161762')
    expect((screen.getByLabelText('主管机关') as HTMLInputElement).value).toBe(DEFAULTS.court)
  })

  it('收案日期默认今天，且随请求一起发出（二审/执行可回填历史日期）', async () => {
    const today = (() => {
      const d = new Date()
      return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
    })()
    setup()
    expect((screen.getByLabelText('收案日期') as HTMLInputElement).value).toBe(today)

    fireEvent.change(screen.getByLabelText('收案日期'), { target: { value: '2026-07-07' } })
    fireEvent.click(screen.getByRole('button', { name: '新建案件' }))

    await waitFor(() => expect(api.createCaseUnderContract).toHaveBeenCalledTimes(1))
    expect(api.createCaseUnderContract.mock.calls[0]![0]).toMatchObject({ startDate: '2026-07-07' })
  })

  it('提交带上 contract_id / 阶段 / 案型 / 金额 / 法院，成功后把新案件 id 交回页面', async () => {
    const { onSaved, onClose } = setup()
    fireEvent.click(screen.getByRole('button', { name: '新建案件' }))

    await waitFor(() => expect(api.createCaseUnderContract).toHaveBeenCalledTimes(1))
    expect(api.createCaseUnderContract).toHaveBeenCalledWith({
      contractId: 448,
      name: DEFAULTS.name,
      stage: 'enforcement',
      caseType: 'civil',
      cause: DEFAULTS.cause,
      targetAmount: 161762,
      court: DEFAULTS.court,
      isFiled: false,
      startDate: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/),
      // 唯一来源才写血缘：这条新案件接在上一程那个案件后面
      previousCaseId: 12,
    })
    expect(onSaved).toHaveBeenCalledWith(99)
    expect(onClose).toHaveBeenCalled()
  })

  it('上一阶段分叉（两个案件）：不写血缘，并在弹窗里说清「为什么没接」', async () => {
    setup({ source: { caseId: null, count: 2, stage: '一审' } })

    // 分叉时必须明说，否则律师只会以为血缘功能坏了
    expect(screen.getByText(/有 2\s*个案件/)).toBeTruthy()
    expect(screen.getByText(/先不写前序/)).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '新建案件' }))
    await waitFor(() => expect(api.createCaseUnderContract).toHaveBeenCalledTimes(1))
    // 传 null（api 层会把它从请求体里丢掉，见 case-create.ts）
    expect(api.createCaseUnderContract.mock.calls[0]![0].previousCaseId).toBeNull()
  })

  it('唯一来源：弹窗明说接在哪一程后面', () => {
    setup({ source: { caseId: 12, count: 1, stage: '二审' } })
    expect(screen.getByText(/前序案件/)).toBeTruthy()
    expect(screen.getByText('二审')).toBeTruthy()
  })

  it('名称为空时不可提交（不发请求）', () => {
    setup({ defaults: { ...DEFAULTS, name: '  ' } })
    expect((screen.getByRole('button', { name: '新建案件' }) as HTMLButtonElement).disabled).toBe(true)
    expect(api.createCaseUnderContract).not.toHaveBeenCalled()
  })

  it('后端拒绝（如「合同未激活」）原样展示，且停在弹窗里不清空输入', async () => {
    api.createCaseUnderContract.mockRejectedValueOnce(new Error('合同未激活'))
    setup()
    fireEvent.click(screen.getByRole('button', { name: '新建案件' }))

    expect(await screen.findByText(/合同未激活/)).toBeTruthy()
    expect((screen.getByLabelText('案件名称') as HTMLInputElement).value).toBe(DEFAULTS.name)
  })
})
