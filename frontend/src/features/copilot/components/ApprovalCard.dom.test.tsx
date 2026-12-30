// @vitest-environment jsdom
/**
 * ApprovalCard 测试（jsdom）。
 *
 * 高危工具调用审批卡：300 秒不决定由服务端按拒绝处理（fail-closed），
 * 卡上带倒计时。关键不变量：
 * - 倒计时按 receivedAt 计算剩余秒数，到 0 后显示「已超时（按拒绝处理）」
 * - 已决态显示「已同意 / 已拒绝」且隐藏按钮（不能再改）
 * - 未决且未超时才显示同意/拒绝按钮，并各自下发对应布尔
 * - 参数预览为空时不渲染预览行
 *
 * 另锁 PIT-006（选词 Enter 不得拒批）与 `save_user_skill` 全文/已读解锁。
 */
import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const storeMock = vi.hoisted(() => ({
  // 模型记忆：切会话时装回本地选择、用服务端 llm_model 兜底（见 store/answers.ts）
  hydrateAnswerSelection: vi.fn(),
  seedAnswerModel: vi.fn(), decide: vi.fn() }))
vi.mock('../store', () => ({
  useCopilot: (sel: (s: typeof storeMock) => unknown) => sel(storeMock),
}))

import { ApprovalCard } from './ApprovalCard'
import type { PendingApproval } from '../types'

function approval(over: Partial<PendingApproval> = {}): PendingApproval {
  return {
    approvalId: 'a1',
    toolName: 'delete_file',
    toolArgs: { path: '/tmp/x.pdf' },
    message: '将删除 3 个文件',
    receivedAt: Date.now(),
    decided: null,
    ...over,
  } as PendingApproval
}


/** 派发带指定 timeStamp 的事件：jsdom 的 Event.timeStamp 只读，只能盖成自有属性 */
function dispatchAt(target: HTMLElement, event: Event, timeStamp: number): void {
  Object.defineProperty(event, 'timeStamp', { value: timeStamp, configurable: true })
  act(() => {
    target.dispatchEvent(event)
  })
}

function keyDown(target: HTMLElement, key: string, timeStamp: number): KeyboardEvent {
  const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true })
  dispatchAt(target, event, timeStamp)
  return event
}

/** 3KB 级正文（20 倍于 160 字预览）；末尾标记只在「一个字都没截断」时可见 */
const SKILL_BODY = `## 审查口径\n${'逐条比对法条与合同约定。'.repeat(260)}\n【正文结尾】`

function skillApproval(over: Partial<PendingApproval> = {}): PendingApproval {
  return approval({
    toolName: 'mcp__fachuan__save_user_skill',
    toolArgs: { name: 'contract-review', title: '合同审查', description: '逐条审合同', body: SKILL_BODY },
    message: '',
    ...over,
  })
}

function approveButton(): HTMLButtonElement {
  return screen.getByRole('button', { name: '同意' }) as HTMLButtonElement
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.useFakeTimers()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('ApprovalCard：倒计时', () => {
  it('初始显示剩余时间（5:00 附近）', () => {
    const { container } = render(<ApprovalCard approval={approval()} />)
    // 刚收到 → 约 5:00
    expect(container.textContent).toMatch(/4:5\d|5:00/)
    container.remove()
  })

  it('过 60 秒后倒计时减少', () => {
    const receivedAt = Date.now()
    const { container } = render(<ApprovalCard approval={approval({ receivedAt })} />)

    act(() => {
      vi.advanceTimersByTime(60_000)
      // interval 每秒触发一次；推进后剩余约 4:00
    })
    expect(container.textContent).toMatch(/3:5\d|4:00/)
    container.remove()
  })

  it('超过 300 秒显示已超时（按拒绝处理）', () => {
    const receivedAt = Date.now()
    const { container } = render(<ApprovalCard approval={approval({ receivedAt })} />)

    act(() => {
      vi.advanceTimersByTime(301_000)
    })
    expect(container.textContent).toContain('已超时（按拒绝处理）')
    container.remove()
  })
})

describe('ApprovalCard：已决态', () => {
  it('已同意：显示「已同意」且无按钮', () => {
    const { container } = render(<ApprovalCard approval={approval({ decided: 'approved' })} />)
    expect(container.textContent).toContain('已同意')
    expect(screen.queryByRole('button', { name: '同意' })).toBeNull()
    expect(screen.queryByRole('button', { name: '拒绝' })).toBeNull()
    container.remove()
  })

  it('已拒绝：显示「已拒绝」且无按钮', () => {
    const { container } = render(<ApprovalCard approval={approval({ decided: 'rejected' })} />)
    expect(container.textContent).toContain('已拒绝')
    expect(screen.queryByRole('button', { name: '同意' })).toBeNull()
    container.remove()
  })

  it('已决态不再启动倒计时（剩余时间文案被已决态覆盖）', () => {
    const { container } = render(<ApprovalCard approval={approval({ decided: 'approved' })} />)
    act(() => {
      vi.advanceTimersByTime(400_000)
    })
    expect(container.textContent).not.toContain('已超时')
    expect(container.textContent).toContain('已同意')
    container.remove()
  })
})

describe('ApprovalCard：决定', () => {
  it('点同意下发 approved=true', () => {
    const { container } = render(<ApprovalCard approval={approval()} />)
    fireEvent.click(screen.getByRole('button', { name: '同意' }))
    expect(storeMock.decide).toHaveBeenCalledWith('a1', true)
    container.remove()
  })

  it('点拒绝：第一步展开理由输入，第二步确认提交（P1-5 附理由）', () => {
    const { container } = render(<ApprovalCard approval={approval()} />)
    // 第一步：展开理由输入（不提交决定）
    fireEvent.click(screen.getByRole('button', { name: '拒绝' }))
    expect(storeMock.decide).not.toHaveBeenCalled()
    expect(screen.getByPlaceholderText(/拒绝理由/)).toBeTruthy()
    // 第二步：确认拒绝
    fireEvent.click(screen.getByRole('button', { name: '确认拒绝' }))
    expect(storeMock.decide).toHaveBeenCalledWith('a1', false, '')
    container.remove()
  })

  it('填拒绝理由后随确认一起提交', () => {
    const { container } = render(<ApprovalCard approval={approval()} />)
    fireEvent.click(screen.getByRole('button', { name: '拒绝' }))
    fireEvent.change(screen.getByPlaceholderText(/拒绝理由/), { target: { value: '金额不对' } })
    fireEvent.click(screen.getByRole('button', { name: '确认拒绝' }))
    expect(storeMock.decide).toHaveBeenCalledWith('a1', false, '金额不对')
    container.remove()
  })

  it('超时后不再显示决定按钮（只能等 fail-closed）', () => {
    const receivedAt = Date.now()
    const { container } = render(<ApprovalCard approval={approval({ receivedAt })} />)

    act(() => {
      vi.advanceTimersByTime(301_000)
    })
    expect(screen.queryByRole('button', { name: '同意' })).toBeNull()
    expect(screen.queryByRole('button', { name: '拒绝' })).toBeNull()
    container.remove()
  })
})

describe('ApprovalCard：内容展示', () => {
  it('显示工具简称与消息正文', () => {
    const { container } = render(<ApprovalCard approval={approval()} />)
    expect(container.textContent).toContain('需要确认')
    expect(container.textContent).toContain('将删除 3 个文件')
    container.remove()
  })

  it('有参数时渲染参数预览', () => {
    const { container } = render(<ApprovalCard approval={approval()} />)
    expect(container.textContent).toContain('/tmp/x.pdf')
    container.remove()
  })

  it('参数为空时不渲染预览行', () => {
    const { container } = render(<ApprovalCard approval={approval({ toolArgs: {} })} />)
    expect(container.textContent).not.toContain('/tmp/x.pdf')
    container.remove()
  })
})

describe('ApprovalCard：风险分级（P0-3）', () => {
  it('紧急级：首次点击只解锁，再次点击才真正同意', () => {
    const { container } = render(
      <ApprovalCard approval={approval({ riskLevel: 'critical', needsSecondConfirmation: true })} />,
    )
    expect(container.textContent).toContain('紧急')

    const btn = screen.getByRole('button', { name: '同意' })
    fireEvent.click(btn)
    // 首击不提交，只变成「再次确认执行」
    expect(storeMock.decide).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: '再次确认执行' })).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '再次确认执行' }))
    expect(storeMock.decide).toHaveBeenCalledWith('a1', true)
    container.remove()
  })

  it('紧急级二次确认解锁后 8 秒不动作自动收回', () => {
    const { container } = render(
      <ApprovalCard approval={approval({ riskLevel: 'critical' })} />,
    )
    fireEvent.click(screen.getByRole('button', { name: '同意' }))
    expect(screen.getByRole('button', { name: '再次确认执行' })).toBeTruthy()

    act(() => {
      vi.advanceTimersByTime(8100)
    })
    // 收回后回到「同意」初始态，且未提交
    expect(screen.getByRole('button', { name: '同意' })).toBeTruthy()
    expect(storeMock.decide).not.toHaveBeenCalled()
    container.remove()
  })

  it('紧急级倒计时按 900 秒口径（15:00 附近）', () => {
    const { container } = render(<ApprovalCard approval={approval({ riskLevel: 'critical' })} />)
    expect(container.textContent).toMatch(/14:5\d|15:00/)
    container.remove()
  })

  it('离线待审：显示「后台任务」标记与等待确认文案，倒计时按 7200 秒口径', () => {
    const { container } = render(
      <ApprovalCard approval={approval({ offline: true, riskLevel: 'high', message: '', receivedAt: Date.now() - 60_000 })} />,
    )
    expect(container.textContent).toContain('后台任务')
    expect(container.textContent).toContain('等待你确认')
    // 7200s - 60s ≈ 119:00（格式 m:ss，分钟数不补零）
    expect(container.textContent).toMatch(/118:5\d|119:00/)
    container.remove()
  })
})

describe('ApprovalCard：按栏归位（多答）', () => {
  it('卡上带 agent 时显示栏标签（与栏头同一套文案，不是原始 kind）', () => {
    const { container } = render(
      <ApprovalCard approval={approval({ agent: 'dsh', runId: 's-1:dsh:1' })} />,
    )
    const tag = container.querySelector('[data-testid="approval-agent"]')
    expect(tag?.textContent).toBe('DeepSeek Harness')
    expect(tag?.getAttribute('title')).toContain('这一栏')
    container.remove()
  })

  it('单栏 / 旧后端（agent 为空串）不渲染栏标签', () => {
    const { container } = render(<ApprovalCard approval={approval({ agent: '' })} />)
    expect(container.querySelector('[data-testid="approval-agent"]')).toBeNull()
    container.remove()
  })

  it('同名工具在两个栏同时挂起：两张卡共存，各自按 approvalId 决定', () => {
    render(
      <>
        <ApprovalCard approval={approval({ approvalId: 'a-pi', toolName: 'mcp__fachuan__delete_case', agent: 'pi' })} />
        <ApprovalCard approval={approval({ approvalId: 'a-dsh', toolName: 'mcp__fachuan__delete_case', agent: 'dsh' })} />
      </>,
    )
    expect(screen.getAllByTestId('approval-agent').map((el) => el.textContent)).toEqual([
      'Pi',
      'DeepSeek Harness',
    ])

    const approveButtons = screen.getAllByRole('button', { name: '同意' })
    expect(approveButtons).toHaveLength(2)
    fireEvent.click(approveButtons[0]!)
    fireEvent.click(approveButtons[1]!)
    expect(storeMock.decide).toHaveBeenNthCalledWith(1, 'a-pi', true)
    expect(storeMock.decide).toHaveBeenNthCalledWith(2, 'a-dsh', true)
  })
})

describe('ApprovalCard：拒绝理由框的 IME 守卫（PIT-006）', () => {
  it('compositionEnd 后 80ms 内的 Enter 不拒批，80ms 后的 Enter 才拒批', () => {
    render(<ApprovalCard approval={approval()} />)
    fireEvent.click(screen.getByRole('button', { name: '拒绝' }))
    const input = screen.getByPlaceholderText(/拒绝理由/)

    // 中文输入法选词：start → 打字 → end（WebKit 先派发 compositionend、再派发 keydown）
    fireEvent.compositionStart(input)
    fireEvent.change(input, { target: { value: '金额不对' } })
    dispatchAt(input, new CompositionEvent('compositionend', { bubbles: true }), 1000)

    // 选词确认的 Enter（end 后 10ms）：不得下发决定，且默认行为被吞掉
    const trailing = keyDown(input, 'Enter', 1010)
    expect(storeMock.decide).not.toHaveBeenCalled()
    expect(trailing.defaultPrevented).toBe(true)

    // 律师事后真按的 Enter（end 后 81ms，出了尾随窗口）：正常拒批并带上理由
    keyDown(input, 'Enter', 1081)
    expect(storeMock.decide).toHaveBeenCalledWith('a1', false, '金额不对')
  })
})

describe('ApprovalCard：save_user_skill 全文展示与已读解锁', () => {
  it('渲染 3KB 正文全文（不是 160 字预览）；未勾「已阅读」时「同意」不可点', () => {
    const { container } = render(<ApprovalCard approval={skillApproval()} />)
    const body = container.querySelector('[data-testid="approval-skill-body"]')
    expect(SKILL_BODY.length).toBeGreaterThan(3000)
    // 逐字相等 = 一个字都没截断；末尾标记再断一次，失败时一眼看出截断位置
    expect(body?.textContent).toBe(SKILL_BODY)
    expect(body?.textContent).toContain('【正文结尾】')
    expect(container.textContent).toContain('合同审查')
    expect(container.textContent).toContain('/skill:contract-review')
    expect(container.textContent).toContain('保存后，此后每轮对话都会带着这段指令（个人作用域）')

    expect(approveButton().disabled).toBe(true)
    fireEvent.click(approveButton())
    expect(storeMock.decide).not.toHaveBeenCalled()
    fireEvent.click(screen.getByLabelText('已阅读上述指令全文'))
    expect(approveButton().disabled).toBe(false)
    fireEvent.click(approveButton())
    expect(storeMock.decide).toHaveBeenCalledWith('a1', true)
  })
})

describe('ApprovalCard：技能写工具（delete / submit）展示 key 与后果', () => {
  it('delete 说清不可恢复；submit 展示目标作用域与「审批通过前不生效」', () => {
    const del = render(
      <ApprovalCard approval={approval({ toolName: 'mcp__fachuan__delete_user_skill', toolArgs: { key: 'user:abc' } })} />,
    )
    expect(del.container.textContent).toContain('user:abc')
    expect(del.container.textContent).toContain('不可恢复')
    const sub = render(
      <ApprovalCard approval={approval({ toolName: 'mcp__fachuan__submit_skill_for_review', toolArgs: { key: 'user:abc', target_scope: 'firm' } })} />,
    )
    expect(sub.container.textContent).toContain('user:abc')
    expect(sub.container.textContent).toContain('所内（全所律师）')
    expect(sub.container.textContent).toContain('审批通过前不生效')
  })
})


describe('ApprovalCard：高危写工具完整参数与已读解锁（227-fe-copilot-1）', () => {
  it('rewrite_folder_file：replacement 超过 160 字也一字不截，未勾「已阅读」时「同意」不可点', () => {
    const replacement = `甲方应在本协议签署后按约定付款；${'若逾期则按日万分之五计违约金。'.repeat(8)}最终条款：违约金不低于合同总额的百分之十【改写结尾】`
    const { container } = render(
      <ApprovalCard
        approval={approval({
          toolName: 'mcp__fachuan__rewrite_folder_file',
          toolArgs: {
            subpath: '1-合同/example.docx',
            original: '违约金不超过合同总额的百分之十',
            replacement,
            contract_id: 7,
          },
        })}
      />,
    )
    const full = container.querySelector('[data-testid="approval-args-full"]')
    expect(replacement.length).toBeGreaterThan(160)
    expect(full?.textContent).toContain('【改写结尾】')
    expect(full?.textContent).toContain('不低于合同总额的百分之十')
    // JSON 完整：包含尾部字段，且不以 160 字省略号结尾
    expect(full?.textContent).toMatch(/"contract_id": 7/)
    expect(full?.textContent).not.toContain('…')

    expect(approveButton().disabled).toBe(true)
    fireEvent.click(approveButton())
    expect(storeMock.decide).not.toHaveBeenCalled()
    fireEvent.click(screen.getByLabelText('已阅读上述参数全文'))
    expect(approveButton().disabled).toBe(false)
    fireEvent.click(approveButton())
    expect(storeMock.decide).toHaveBeenCalledWith('a1', true)
    container.remove()
  })

  it('apply_document_revisions / add_document_comments：多条 patches/comments 全部出现在 DOM', () => {
    const patches = Array.from({ length: 4 }, (_, i) => ({
      selection: `原文条款第 ${i + 1} 条`,
      suggested: `改写后的条款第 ${i + 1} 条（尾部标记）`,
    }))
    const { container } = render(
      <ApprovalCard
        approval={approval({
          toolName: 'mcp__fachuan__apply_document_revisions',
          toolArgs: { subpath: 'doc.docx', patches, case_id: 12 },
        })}
      />,
    )
    const full = container.querySelector('[data-testid="approval-args-full"]')
    expect(full?.textContent).toContain('改写后的条款第 4 条（尾部标记）')
    expect(full?.textContent).toContain('原文条款第 1 条')
    expect(approveButton().disabled).toBe(true)
    container.remove()

    const comments = [{ selection: '第一条', text: '违约金无上限，需人工判断' }]
    const second = render(
      <ApprovalCard
        approval={approval({
          toolName: 'mcp__fachuan__add_document_comments',
          toolArgs: { subpath: 'doc.docx', comments, contract_id: 3 },
        })}
      />,
    )
    expect(second.container.querySelector('[data-testid="approval-args-full"]')?.textContent).toContain(
      '违约金无上限，需人工判断',
    )
    expect(second.container.textContent).toContain('已阅读上述参数全文')
  })

  it('create_folder_file：markdown 正文完整展示', () => {
    const markdown = `# 标题\n\n${'正文段落。'.repeat(40)}\n\n【markdown 结尾】`
    const { container } = render(
      <ApprovalCard
        approval={approval({
          toolName: 'create_folder_file',
          toolArgs: { name: '新文书', contract_id: 5, paragraphs: ['第一段'], markdown },
        })}
      />,
    )
    const full = container.querySelector('[data-testid="approval-args-full"]')
    expect(full?.textContent).toContain('【markdown 结尾】')
    expect(full?.textContent).toContain('第一段')
    expect(approveButton().disabled).toBe(true)
  })

  it('execute_court_filing：extra 尾部字段可见，漏看即同意被拦住', () => {
    const { container } = render(
      <ApprovalCard
        approval={approval({
          toolName: 'mcp__fachuan__execute_court_filing',
          toolArgs: { case_id: 99, extra: { remark: '尾部字段：递交法院', amount: '100000' } },
        })}
      />,
    )
    const full = container.querySelector('[data-testid="approval-args-full"]')
    expect(full?.textContent).toContain('尾部字段：递交法院')
    expect(full?.textContent).toContain('100000')
    expect(approveButton().disabled).toBe(true)
  })

  it('upload_contract_for_review：base64 默认折成字节摘要，展开后显示原文；未勾选不可同意', () => {
    const b64 = 'A'.repeat(200)
    const { container } = render(
      <ApprovalCard
        approval={approval({
          toolName: 'mcp__fachuan__upload_contract_for_review',
          toolArgs: { filename: '合同.pdf', file_content_base64: b64 },
        })}
      />,
    )
    const full = container.querySelector('[data-testid="approval-args-full"]')
    expect(full?.textContent).toContain('合同.pdf')
    expect(full?.textContent).toContain('[base64 150 字节]')
    expect(full?.textContent).not.toContain(b64)
    expect(approveButton().disabled).toBe(true)

    fireEvent.click(screen.getByRole('button', { name: '展开完整参数（含 base64 原文）' }))
    expect(container.querySelector('[data-testid="approval-args-full"]')?.textContent).toContain(b64)

    fireEvent.click(screen.getByLabelText('已阅读上述参数全文'))
    expect(approveButton().disabled).toBe(false)
  })

  it('非不可逆写工具（delete_file）也展示完整参数，但保持原有不锁定语义', () => {
    const longPath = `${'层/'.repeat(120)}file.pdf`
    const { container } = render(<ApprovalCard approval={approval({ toolArgs: { path: longPath } })} />)
    const full = container.querySelector('[data-testid="approval-args-full"]')
    expect(full?.textContent).toContain(longPath)
    expect(full?.textContent).not.toContain('…')
    expect(screen.queryByLabelText('已阅读上述参数全文')).toBeNull()
    expect(approveButton().disabled).toBe(false)
    fireEvent.click(approveButton())
    expect(storeMock.decide).toHaveBeenCalledWith('a1', true)
    container.remove()
  })
})

describe('ApprovalCard：记忆/项目笔记写工具（B-INJ-10）全文展示与已读解锁', () => {
  const longNote = `对方已同意分三期支付，底线 80 万；${'补充理由。'.repeat(30)}【结尾】`

  it('remember 展示内容全文；未勾「已阅读」时「同意」不可点', () => {
    const { container } = render(
      <ApprovalCard approval={approval({ toolName: 'mcp__fachuan__remember', toolArgs: { content: longNote, kind: 'preference' } })} />,
    )
    const content = container.querySelector('[data-testid="approval-memory-content"]')
    expect(content?.textContent).toBe(longNote)
    expect(container.textContent).toContain('跨会话生效')
    expect(approveButton().disabled).toBe(true)
    fireEvent.click(approveButton())
    expect(storeMock.decide).not.toHaveBeenCalled()
    fireEvent.click(screen.getByLabelText('已阅读上述内容全文'))
    expect(approveButton().disabled).toBe(false)
    fireEvent.click(approveButton())
    expect(storeMock.decide).toHaveBeenCalledWith('a1', true)
  })

  it('save_project_note / save_case_note 展示锚点与同团队可见提示', () => {
    const proj = render(
      <ApprovalCard approval={approval({ toolName: 'mcp__fachuan__save_project_note', toolArgs: { content: '争点是时效', contract_id: 88 } })} />,
    )
    expect(proj.container.textContent).toContain('contract_id=88')
    expect(proj.container.textContent).toContain('同团队所有律师')
    const cas = render(
      <ApprovalCard approval={approval({ toolName: 'mcp__fachuan__save_case_note', toolArgs: { content: '本案证人反复', case_id: 9 } })} />,
    )
    expect(cas.container.textContent).toContain('case_id=9')
    expect(cas.container.textContent).toContain('本案')
  })

  it('restore_memory 展示 memory_id 且不要求勾选已读（无正文可读）', () => {
    const { container } = render(
      <ApprovalCard approval={approval({ toolName: 'mcp__fachuan__restore_memory', toolArgs: { memory_id: 'm-9' } })} />,
    )
    expect(container.textContent).toContain('m-9')
    expect(container.textContent).toContain('恢复生效')
    expect(approveButton().disabled).toBe(false)
  })
})
