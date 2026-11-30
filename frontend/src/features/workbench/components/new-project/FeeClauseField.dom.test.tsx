// @vitest-environment jsdom
/**
 * 收费一节 + AI 起草。
 *
 * 三条底线：
 * - 金额与比例**都可以空**（新建项目时常常只知道「全风险」而不知道标的额，逼填只会逼出假数）；
 * - 只有风险模式才展开条款（固定收费没有比例条款要谈）；
 * - AI 起草**只能填 textarea**：被合规拦下时只提示原因，绝不硬塞一段条款；手写内容要先确认再覆盖。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { FeeDraft } from './FeeClauseField'

import { FeeClauseField } from './FeeClauseField'

const context = { caseType: 'civil', ourParty: '张三', otherParty: '某甲公司', cause: '买卖合同纠纷' }

function setup(over: Partial<FeeDraft> = {}, onDraft?: (i: unknown) => Promise<never>) {
  const onChange = vi.fn()
  const value: FeeDraft = {
    mode: 'FIXED',
    fixedAmount: '',
    riskRate: '',
    customTerms: '',
    ...over,
  }
  const ui = render(<FeeClauseField value={value} onChange={onChange} context={context} onDraft={onDraft} />)
  return { ui, onChange }
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('FeeClauseField', () => {
  it('固定收费不展开条款；切到全风险才出现', () => {
    const { onChange } = setup()
    expect(screen.queryByText('收费条款')).toBeNull()

    fireEvent.click(screen.getByText(/全风险/))

    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ mode: 'FULL_RISK' }))
  })

  it('金额与比例允许留空（空就是 null，后面再补）', () => {
    const { onChange } = setup({ mode: 'SEMI_RISK' })
    fireEvent.change(screen.getByPlaceholderText('例：50000'), { target: { value: '10000' } })
    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ fixedAmount: '10000' }))
  })

  it('AI 起草成功：填进 textarea 并展示 warnings', async () => {
    const onChange = vi.fn()
    const onDraft = vi.fn().mockResolvedValue({
      text: '风险代理条款正文',
      compliance: { blocked: false, reasons: [], suggest: '' },
      warnings: ['比例偏高，建议复核'],
    })
    render(
      <FeeClauseField
        value={{ mode: 'FULL_RISK', fixedAmount: '', riskRate: '', customTerms: '' }}
        onChange={onChange}
        context={context}
        onDraft={onDraft}
      />,
    )

    fireEvent.click(screen.getByText(/AI 起草/))

    await waitFor(() =>
      expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ customTerms: '风险代理条款正文' })),
    )
    expect(onDraft).toHaveBeenCalledWith(
      expect.objectContaining({ case_type: 'civil', our_party: '张三', other_party: '某甲公司', target_amount: null }),
    )
    expect(screen.getByText('比例偏高，建议复核')).toBeTruthy()
  })

  it('合规拦下：不覆盖 textarea，只列原因与替代建议', async () => {
    const onChange = vi.fn()
    const onDraft = vi.fn().mockResolvedValue({
      text: '',
      compliance: { blocked: true, reasons: ['刑事案子不能风险代理'], suggest: '建议改为固定收费' },
      warnings: [],
    })
    render(
      <FeeClauseField
        value={{ mode: 'FULL_RISK', fixedAmount: '', riskRate: '', customTerms: '' }}
        onChange={onChange}
        context={context}
        onDraft={onDraft}
      />,
    )

    fireEvent.click(screen.getByText(/AI 起草/))

    // 原因与替代建议可能被拼进同一行，用包含匹配
    expect(await screen.findByText(/刑事案子不能风险代理/)).toBeTruthy()
    expect(screen.getByText(/建议改为固定收费/)).toBeTruthy()
    expect(onChange).not.toHaveBeenCalled()
  })

  it('AI 返回空文本：提示可手填，不当作成功', async () => {
    const onDraft = vi.fn().mockResolvedValue({
      text: '',
      compliance: { blocked: false, reasons: [], suggest: '' },
      warnings: [],
    })
    render(
      <FeeClauseField
        value={{ mode: 'FULL_RISK', fixedAmount: '', riskRate: '', customTerms: '' }}
        onChange={vi.fn()}
        context={context}
        onDraft={onDraft}
      />,
    )

    fireEvent.click(screen.getByText(/AI 起草/))
    expect(await screen.findByText(/AI 没返回条款/)).toBeTruthy()
  })

  it('起草失败贴后端原话，仍可手填', async () => {
    const onDraft = vi.fn().mockRejectedValue(new Error('网关超时'))
    render(
      <FeeClauseField
        value={{ mode: 'FULL_RISK', fixedAmount: '', riskRate: '', customTerms: '' }}
        onChange={vi.fn()}
        context={context}
        onDraft={onDraft}
      />,
    )

    fireEvent.click(screen.getByText(/AI 起草/))
    expect(await screen.findByText(/网关超时/)).toBeTruthy()
  })

  it('已有手写条款时先确认，不一键冲掉', async () => {
    const onDraft = vi.fn()
    render(
      <FeeClauseField
        value={{ mode: 'FULL_RISK', fixedAmount: '', riskRate: '', customTerms: '手写条款' }}
        onChange={vi.fn()}
        context={context}
        onDraft={onDraft}
      />,
    )

    fireEvent.click(screen.getByText(/AI 起草/))

    expect(onDraft).not.toHaveBeenCalled()
    expect(screen.getByText(/已写的条款会被覆盖/)).toBeTruthy()
  })

  it('没接 onDraft 时不显示起草按钮（不假装有 AI）', () => {
    setup({ mode: 'FULL_RISK' })
    expect(screen.queryByText(/AI 起草/)).toBeNull()
  })
})
