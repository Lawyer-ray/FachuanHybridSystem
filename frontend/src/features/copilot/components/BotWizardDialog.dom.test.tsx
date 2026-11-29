// @vitest-environment jsdom
/**
 * 新建 Bot 向导（jsdom）。守的是「一次填对」与前端的闸门前置：
 *
 * 1. **必填没填就不让点「创建」**：名字空 / 没选后端 / 选了项目或案件却没填 id
 *    （后端 `_validated_scope` 会 400，前端先拦一次，且写明缺什么）；
 * 2. **入参逐字段正确**：`BotIn` 的字段名是 snake_case、与后端同形，
 *    「默认模型」与「全部范围」两个可选字段**干脆不发**（补空串/null 会变成
 *    「明确设成空」，见 `bot-types.ts` 的 `BotIn` 注释）；
 * 3. **失败停在原地**：后端的 409 重名 / 400 范围不合法要渲染在表单里，
 *    不关窗、不把新 bot 交给调用方；
 * 4. **合规信息在选中那一刻就说**：`capabilities.approval` 未声明为 true 的后端
 *    给一行灰字（与 `noApprovalWarn` 同口径）；模型清单为空则整枚下拉消失。
 *
 * 网络全部 mock（`../bot-api`），后端清单来自 store（`../store`）——本组件不发请求。
 */

import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({ createBot: vi.fn() }))
vi.mock('../bot-api', () => apiMock)

// 组件只读 `s.backends`（`GET /agent/backends` 已在别处拉过），所以给一个最小的 store 替身
const storeMock = vi.hoisted(() => ({
  backends: [] as Array<{
    kind: string
    label: string
    description: string
    available: boolean
    reason: string
    capabilities: Record<string, unknown>
    models?: string[]
  }>,
}))
vi.mock('../store', () => ({
  useCopilot: (sel: (s: typeof storeMock) => unknown) => sel(storeMock),
}))

import type { AgentBackendOption, BotIn, BotOut } from '../types'
import { BotWizardDialog, type BotWizardDialogProps } from './BotWizardDialog'

function option(over: Partial<AgentBackendOption> = {}): AgentBackendOption {
  return {
    kind: 'pi',
    label: 'Pi',
    description: 'Pi Agent',
    available: true,
    reason: '',
    capabilities: { approval: true },
    models: [],
    ...over,
  }
}

/** 创建成功的回执（字段与后端 `BotOut` 同形） */
function botOut(over: Partial<BotOut> = {}): BotOut {
  return {
    bot_id: 'b-1',
    name: '建设工程审查',
    agent_kind: 'pi',
    model: 'kimi-2.6',
    scope_origin: 'contract',
    scope_ref_id: 42,
    scope_title: '某银行诉某公司建设工程施工合同纠纷',
    approval_tier: 'ask_all',
    skills: [],
    instructions: '',
    is_builtin: false,
    created_at: '2026-12-01T00:00:00Z',
    ...over,
  }
}

function renderWizard(props: Partial<BotWizardDialogProps> = {}) {
  const onClose = vi.fn()
  const onCreated = vi.fn()
  render(<BotWizardDialog open onClose={onClose} onCreated={onCreated} {...props} />)
  return { onClose, onCreated }
}

function createButton(): HTMLButtonElement {
  return screen.getByRole('button', { name: '创建' }) as HTMLButtonElement
}

/** 步骤 ① 选后端 */
function pickAgent(label: string): void {
  fireEvent.click(screen.getByRole('radio', { name: label }))
}

function typeName(value: string): void {
  fireEvent.change(screen.getByLabelText(/名字/), { target: { value } })
}

beforeEach(() => {
  vi.clearAllMocks()
  storeMock.backends = [
    option({ kind: 'pi', label: 'Pi', models: ['kimi-2.6', 'gpt-5.1'] }),
    option({ kind: 'dsh', label: 'DeepSeek Harness' }),
  ]
})

describe('BotWizardDialog：必填闸门', () => {
  it('名字为空时「创建」不可点', () => {
    renderWizard()
    pickAgent('Pi')
    expect(createButton().disabled).toBe(true)

    typeName('建设工程审查')
    expect(createButton().disabled).toBe(false)
  })

  it('没选后端时「创建」不可点（agent_kind 建完就不能换）', () => {
    renderWizard()
    typeName('建设工程审查')
    expect(createButton().disabled).toBe(true)
  })

  it('选了「单个项目」却没填 id：不可点且写明缺什么', () => {
    renderWizard({ defaultScopeOrigin: 'contract' })
    pickAgent('Pi')
    typeName('建设工程审查')
    // 后端 _validated_scope：contract / case 必须带 id
    expect(screen.getByText('请填写项目 id')).toBeTruthy()
    expect(createButton().disabled).toBe(true)

    fireEvent.change(screen.getByLabelText('项目 id'), { target: { value: '42' } })
    expect(createButton().disabled).toBe(false)
  })

  it('「全部」范围不需要 id，且默认档位是「只问有风险的」', () => {
    renderWizard()
    pickAgent('Pi')
    typeName('建设工程审查')
    expect((screen.getByRole('radio', { name: '只问有风险的' }) as HTMLInputElement).checked).toBe(true)
    expect(screen.queryByLabelText('项目 id')).toBeNull()
    expect(createButton().disabled).toBe(false)
  })
})

describe('BotWizardDialog：提交', () => {
  it('三步填完后创建：createBot 收到逐字段正确的入参，新 bot 交给调用方并关窗', async () => {
    const { onClose, onCreated } = renderWizard({ defaultScopeOrigin: 'contract' })
    const created = botOut()
    apiMock.createBot.mockResolvedValue(created)

    pickAgent('Pi')
    fireEvent.change(screen.getByRole('combobox', { name: 'Pi 使用的模型' }), { target: { value: 'kimi-2.6' } })
    fireEvent.change(screen.getByLabelText('项目 id'), { target: { value: '42' } })
    fireEvent.click(screen.getByRole('radio', { name: '每次都问' }))
    // 名字前后的空白不该落库
    typeName('  建设工程审查  ')

    fireEvent.click(createButton())

    await waitFor(() => expect(onCreated).toHaveBeenCalledWith(created))
    expect(apiMock.createBot).toHaveBeenCalledTimes(1)
    const payload: BotIn | undefined = apiMock.createBot.mock.calls[0]?.[0]
    expect(payload).toEqual({
      name: '建设工程审查',
      agent_kind: 'pi',
      model: 'kimi-2.6',
      scope_origin: 'contract',
      scope_ref_id: 42,
      approval_tier: 'ask_all',
    } satisfies BotIn)
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('默认模型 + 全部范围：可选字段干脆不发（不补空串 / null）', async () => {
    renderWizard()
    apiMock.createBot.mockResolvedValue(botOut({ scope_origin: 'global', scope_ref_id: null, model: '' }))

    pickAgent('Pi')
    typeName('建设工程审查')
    fireEvent.click(createButton())

    await waitFor(() => expect(apiMock.createBot).toHaveBeenCalledTimes(1))
    const payload: BotIn | undefined = apiMock.createBot.mock.calls[0]?.[0]
    // 没选具体模型 / 没填范围 id：这两个键**根本不在** body 里（不是空串、不是 null）
    expect(payload).not.toHaveProperty('model')
    expect(payload).not.toHaveProperty('scope_ref_id')
    // toStrictEqual：连 `model: undefined` 这类「发了但没值」的写法也不接受
    expect(payload).toStrictEqual({
      name: '建设工程审查',
      agent_kind: 'pi',
      scope_origin: 'global',
      approval_tier: 'ask_risky',
    } satisfies BotIn)
  })

  it('创建失败：后端消息渲染在表单里，不关窗也不交出 bot', async () => {
    const { onClose, onCreated } = renderWizard()
    apiMock.createBot.mockRejectedValue({ data: { message: '该范围下已有同名 Bot：建设工程审查' } })

    pickAgent('Pi')
    typeName('建设工程审查')
    fireEvent.click(createButton())

    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('该范围下已有同名 Bot：建设工程审查'),
    )
    expect(onCreated).not.toHaveBeenCalled()
    expect(onClose).not.toHaveBeenCalled()
    // 失败后还能改名字重试：按钮回到可用
    expect(createButton().disabled).toBe(false)
  })
})

describe('BotWizardDialog：后端能力披露', () => {
  it('没有人工审批卡的后端：选中后给一行灰字，模型清单为空则没有下拉', () => {
    storeMock.backends = [option({ kind: 'dsh', label: 'DeepSeek Harness', capabilities: { approval: false } })]
    renderWizard()

    pickAgent('DeepSeek Harness')

    expect(screen.getByText('这个后端没有人工审批卡（高危调用仍由 MCP 闸门拦下）')).toBeTruthy()
    expect(screen.queryByRole('combobox')).toBeNull()
  })

  it('模型清单非空才渲染下拉，且首项是「默认模型」', () => {
    renderWizard()
    pickAgent('Pi')

    const select = screen.getByRole('combobox', { name: 'Pi 使用的模型' }) as HTMLSelectElement
    expect(Array.from(select.options).map((o) => o.textContent)).toEqual(['默认模型', 'kimi-2.6', 'gpt-5.1'])
    expect(select.value).toBe('')
  })
})
