// @vitest-environment jsdom
/**
 * 小工具页 · 利冲检查块测试（jsdom）。
 *
 * mock 边界：`usePartyConflict` 换成可控桩（真实 hook 行为由 party 域、workbench
 * 的利冲测试覆盖），`OaLoginPanel` 换成按钮桩（避免拉起扫码轮询）。这里钉住：
 * - 输入名称/选立场 → 提交调 `check({name, side})`，空名称禁用；
 * - 结果按 verdict / hits / degraded_reason 展示（命中记录逐条列出）；
 * - `needs_oa_login` 时渲染扫码块，扫码成功按**上次的名称与立场**自动重查。
 */
import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const hookMock = vi.hoisted(() => ({
  loading: false,
  result: null as null | Record<string, unknown>,
  check: vi.fn(),
}))

vi.mock('@/features/party', () => ({
  usePartyConflict: () => ({
    loading: hookMock.loading,
    result: hookMock.result,
    check: hookMock.check,
  }),
  CONFLICT_VERDICT: {
    block: { label: '冲突', tone: 'red', advice: '默认冲突建议' },
    approve: { label: '需审批', tone: 'purple', advice: '默认审批建议' },
    review: { label: '待核对', tone: 'yellow', advice: '默认核对建议' },
    none: { label: '无冲突', tone: 'green', advice: '默认无冲突建议' },
    unknown: { label: '无法判定', tone: 'neutral', advice: '默认无法判定建议' },
  },
}))

vi.mock('@/components/shared/OaLoginPanel', () => ({
  OaLoginPanel: ({ onSuccess }: { onSuccess: () => void }) => (
    <button type="button" onClick={onSuccess}>
      OA_LOGIN_PANEL
    </button>
  ),
}))

import { ConflictCheckBlock } from './ConflictCheckBlock'

beforeEach(() => {
  vi.clearAllMocks()
  hookMock.loading = false
  hookMock.result = null
})

describe('ConflictCheckBlock 提交', () => {
  it('空名称时提交按钮禁用；输入名称并选立场后调用 check({name, side})', () => {
    render(<ConflictCheckBlock />)
    const submit = screen.getByRole('button', { name: '检查利冲' }) as HTMLButtonElement
    expect(submit.disabled).toBe(true)

    fireEvent.change(screen.getByLabelText('当事人名称'), { target: { value: ' 某甲公司 ' } })
    fireEvent.change(screen.getByLabelText('立场'), { target: { value: 'OPPOSING' } })
    expect(submit.disabled).toBe(false)
    fireEvent.click(submit)

    expect(hookMock.check).toHaveBeenCalledWith({ name: '某甲公司', side: 'OPPOSING' })
  })

  it('回车提交表单同样触发检查（默认立场 PRINCIPAL）', () => {
    const { container } = render(<ConflictCheckBlock />)
    fireEvent.change(screen.getByLabelText('当事人名称'), { target: { value: '某乙公司' } })
    fireEvent.submit(container.querySelector('form') as HTMLFormElement)
    expect(hookMock.check).toHaveBeenCalledWith({ name: '某乙公司', side: 'PRINCIPAL' })
  })

  it('loading 中：按钮显示「检查中…」且不可点，重复提交不再发请求', () => {
    hookMock.loading = true
    const { container } = render(<ConflictCheckBlock />)
    const btn = screen.getByRole('button', { name: '检查中…' }) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
    fireEvent.change(screen.getByLabelText('当事人名称'), { target: { value: '某乙公司' } })
    fireEvent.submit(container.querySelector('form') as HTMLFormElement)
    expect(hookMock.check).not.toHaveBeenCalled()
  })
})

describe('ConflictCheckBlock 结果展示', () => {
  it('无冲突：展示徽标、条数与建议', () => {
    hookMock.result = {
      verdict: 'none',
      advice: '未发现冲突。',
      total: 0,
      hits: [],
      degraded_reason: null,
      needs_oa_login: false,
    }
    render(<ConflictCheckBlock />)
    expect(screen.getByText('无冲突')).toBeTruthy()
    expect(screen.getByText('没有命中记录')).toBeTruthy()
    expect(screen.getByText('未发现冲突。')).toBeTruthy()
  })

  it('命中记录：逐条展示项目名 / 负责人 / 状态，并计数', () => {
    hookMock.result = {
      verdict: 'block',
      advice: '',
      total: 2,
      hits: [
        {
          role: '对方代理人',
          project_name: '某丙诉某丁案',
          project_no: 'P-001',
          customer_name: '某丁',
          status: '在办',
          status_open: true,
          manager_name: '李律师',
          relation: '原告',
          apptype: 'litigation',
          card_no: '',
        },
      ],
      degraded_reason: null,
      needs_oa_login: false,
    }
    render(<ConflictCheckBlock />)
    expect(screen.getByText('冲突')).toBeTruthy()
    expect(screen.getByText('命中 2 条')).toBeTruthy()
    // advice 为空时回落 CONFLICT_VERDICT 默认建议
    expect(screen.getByText('默认冲突建议')).toBeTruthy()
    expect(screen.getByText('某丙诉某丁案')).toBeTruthy()
    expect(screen.getByText('P-001')).toBeTruthy()
    expect(screen.getByText('在办')).toBeTruthy()
    expect(screen.getByText('负责人 李律师')).toBeTruthy()
  })

  it('降级原因（非登录失效）：用黄色提示条展示；unknown 显示「本次没有结论」', () => {
    hookMock.result = {
      verdict: 'unknown',
      advice: '没查成，请人工核对',
      total: 0,
      hits: [],
      degraded_reason: '没查成：请求超时',
      needs_oa_login: false,
    }
    render(<ConflictCheckBlock />)
    expect(screen.getByText('无法判定')).toBeTruthy()
    expect(screen.getByText('本次没有结论')).toBeTruthy()
    expect(screen.getByText('没查成：请求超时')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'OA_LOGIN_PANEL' })).toBeNull()
  })

  it('OA 登录态失效：渲染扫码块，扫码成功后按上次名称/立场自动重查', () => {
    hookMock.result = {
      verdict: 'unknown',
      advice: '没查成 ≠ 没有冲突。扫码登录后自动重查。',
      total: 0,
      hits: [],
      degraded_reason: null,
      needs_oa_login: true,
    }
    render(<ConflictCheckBlock />)
    fireEvent.change(screen.getByLabelText('当事人名称'), { target: { value: '某戊公司' } })
    fireEvent.click(screen.getByRole('button', { name: '检查利冲' }))
    expect(hookMock.check).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole('button', { name: 'OA_LOGIN_PANEL' }))
    // 自动重查用的是上次提交的参数（表单再改也不会串）
    expect(hookMock.check).toHaveBeenCalledTimes(2)
    expect(hookMock.check).toHaveBeenLastCalledWith({ name: '某戊公司', side: 'PRINCIPAL' })
  })

  it('OA 登录成功但还没查过任何名称：不触发重查', () => {
    hookMock.result = {
      verdict: 'unknown',
      advice: '',
      total: 0,
      hits: [],
      degraded_reason: null,
      needs_oa_login: true,
    }
    render(<ConflictCheckBlock />)
    fireEvent.click(screen.getByRole('button', { name: 'OA_LOGIN_PANEL' }))
    expect(hookMock.check).not.toHaveBeenCalled()
  })
})
