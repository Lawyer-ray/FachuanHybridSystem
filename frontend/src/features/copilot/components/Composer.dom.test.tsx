// @vitest-environment jsdom
/**
 * Composer 测试（jsdom）：Enter 发送、Shift+Enter 换行、IME 组合中不发送、
 * `/` 命令菜单（技能补全 / compact 命令）、底栏上下文水位。
 *
 * TurnStatsView 的两组 describe 已拆到 `TurnStatsView.dom.test.tsx`（同名文件兜回归）。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, waitFor, within } from '@testing-library/react'
import { act } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const copilotState = vi.hoisted(() => ({
  streaming: false,
  queuedSteers: [] as string[],
  pendingFiles: [] as File[],
  pendingRefs: [] as { contractId: number; subpath: string; name: string }[],
  uploadingAttachments: false,
  sessionId: null as string | null,
  messages: [] as unknown[],
  contextUsage: { used: null as number | null, total: null as number | null },
  compacting: false,
  // 输入区上方的后台清单胶囊（BackgroundRuns）：空清单时它自己不渲染
  background: [] as unknown[],
  refreshBackground: vi.fn(async () => {}),
  // ComposerFooter 会渲染 TurnStatsView，它读 turnStats（断言在 TurnStatsView.dom.test.tsx）
  turnStats: {
    firstDeltaAt: null as number | null,
    lastDeltaAt: null as number | null,
    doneAt: null as number | null,
    estTokens: 0,
    exactTokens: null as number | null,
    samples: [] as number[],
  },
  send: vi.fn(),
  stop: vi.fn(),
  steer: vi.fn(),
  followUp: vi.fn(),
  steering: false,
  revokeQueuedSteers: vi.fn(),
  submitTask: vi.fn(),
  addAttachmentFiles: vi.fn(),
  removeAttachmentFile: vi.fn(),
  removeFolderRef: vi.fn(),
  compactContext: vi.fn(),
  // 多答：本轮跑哪几个 AI（默认空 = 单跑会话默认后端）
  backends: [] as { kind: string; label: string; description: string; available: boolean; reason: string; capabilities: Record<string, boolean> }[],
  answerAgents: [] as string[],
  toggleAnswerAgent: vi.fn(),
  selectedAgentKind: '',
}))

vi.mock('../store', () => ({
  useCopilot: Object.assign(
    (selector: (s: typeof copilotState) => unknown) => selector(copilotState),
    { getState: () => copilotState },
  ),
}))

/** 技能清单 mock：菜单数据源（避免真实网络请求） */
const skillsMock = vi.hoisted(() => vi.fn())
vi.mock('../api', () => ({
  // 登录/接入模型入口（AnswerAgentMenu 的 qoder 行会调）
  startQoderLogin: vi.fn(),
  fetchQoderLoginStatus: vi.fn(),
  registerQoderByok: vi.fn(),
  fetchAgentSkills: skillsMock,
}))

/** 技能抽屉开关（`manage-skills` 命令只弹抽屉，抽屉本体不属 Composer） */
const openDrawerSpy = vi.hoisted(() => vi.fn())
vi.mock('../skill-drawer', () => ({
  useSkillDrawer: (selector: (s: { open: boolean; openDrawer: () => void; closeDrawer: () => void }) => unknown) =>
    selector({ open: false, openDrawer: openDrawerSpy, closeDrawer: vi.fn() }),
}))

import { Composer } from './Composer'

/** Composer 带 react-query Provider 渲染（useQuery 技能清单依赖） */
function renderComposer(props: { steerEnabled?: boolean; compactionEnabled?: boolean } = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const rendered = render(
    <QueryClientProvider client={client}>
      <Composer {...props} />
    </QueryClientProvider>,
  )
  return { client, ...rendered }
}

beforeEach(() => {
  copilotState.streaming = false
  copilotState.queuedSteers = []
  copilotState.pendingFiles = []
  copilotState.pendingRefs = []
  copilotState.uploadingAttachments = false
  copilotState.sessionId = null
  copilotState.messages = []
  copilotState.contextUsage = { used: null, total: null }
  copilotState.compacting = false
  copilotState.send = vi.fn()
  copilotState.stop = vi.fn()
  copilotState.steer = vi.fn()
  copilotState.followUp = vi.fn()
  copilotState.steering = false
  copilotState.revokeQueuedSteers = vi.fn()
  copilotState.submitTask = vi.fn()
  copilotState.addAttachmentFiles = vi.fn()
  copilotState.removeAttachmentFile = vi.fn()
  copilotState.removeFolderRef = vi.fn()
  copilotState.compactContext = vi.fn()
  copilotState.backends = []
  copilotState.answerAgents = []
  copilotState.toggleAnswerAgent = vi.fn()
  copilotState.selectedAgentKind = ''
  openDrawerSpy.mockClear()
  skillsMock.mockResolvedValue({
    skills: [
      {
        key: 'builtin:web-research',
        name: 'web-research',
        title: 'web-research',
        description: '联网搜索与网页原文抓取',
        enabled: true,
        source: 'builtin',
        scope: '',
        editable: false,
        version: 0,
      },
      {
        key: 'builtin:deadline-queries',
        name: 'deadline-queries',
        title: 'deadline-queries',
        description: '期限/排期查询',
        enabled: true,
        source: 'builtin',
        scope: '',
        editable: false,
        version: 0,
      },
      {
        key: 'skill:mine-1',
        name: 'my-checklist',
        title: '我的核对清单',
        description: '我的技能（菜单应带「我的」徽标）',
        enabled: true,
        source: 'user',
        scope: 'lawyer',
        editable: true,
        version: 2,
      },
      {
        key: 'builtin:disabled-skill',
        name: 'disabled-skill',
        title: 'disabled-skill',
        description: '已停用',
        enabled: false,
        source: 'builtin',
        scope: '',
        editable: false,
        version: 0,
      },
    ],
  })
  copilotState.turnStats = {
    firstDeltaAt: null,
    lastDeltaAt: null,
    doneAt: null,
    estTokens: 0,
    exactTokens: null,
    samples: [],
  }
})

describe('Composer', () => {
  it('Enter 发送并清空输入', () => {
    const { container } = renderComposer()
    const box = within(container).getByRole('textbox') as HTMLTextAreaElement
    fireEvent.change(box, { target: { value: '你好' } })
    fireEvent.keyDown(box, { key: 'Enter' })
    expect(copilotState.send).toHaveBeenCalledWith('你好', expect.any(Function))
    container.remove()
  })

  it('Shift+Enter 换行不发送', () => {
    const { container } = renderComposer()
    const box = within(container).getByRole('textbox') as HTMLTextAreaElement
    fireEvent.change(box, { target: { value: '你好' } })
    fireEvent.keyDown(box, { key: 'Enter', shiftKey: true })
    expect(copilotState.send).not.toHaveBeenCalled()
    container.remove()
  })

  it('空白输入不发送', () => {
    const { container } = renderComposer()
    const box = within(container).getByRole('textbox') as HTMLTextAreaElement
    fireEvent.change(box, { target: { value: '   ' } })
    fireEvent.keyDown(box, { key: 'Enter' })
    expect(copilotState.send).not.toHaveBeenCalled()
    container.remove()
  })

  it('IME 组合中按 Enter 不发送（中文候选确认）', () => {
    const { container } = renderComposer()
    const box = within(container).getByRole('textbox') as HTMLTextAreaElement
    fireEvent.change(box, { target: { value: '你好' } })
    fireEvent.keyDown(box, { key: 'Enter', isComposing: true })
    expect(copilotState.send).not.toHaveBeenCalled()
    container.remove()
  })

  it('流式中显示停止按钮，点击调用 stop；输入框保持可用', () => {
    copilotState.streaming = true
    const { container } = renderComposer()
    fireEvent.click(within(container).getByRole('button', { name: '停止生成' }))
    expect(copilotState.stop).toHaveBeenCalled()
    // 流式中仍可插话：textarea 未禁用，占位符切为插话提示
    const box = within(container).getByRole('textbox') as HTMLTextAreaElement
    expect(box.disabled).toBe(false)
    expect(box.placeholder).toContain('插话')
    container.remove()
  })

  it('流式中 Enter 发送的是插话（steer）而不是新消息', () => {
    copilotState.streaming = true
    const { container } = renderComposer()
    const box = within(container).getByRole('textbox') as HTMLTextAreaElement
    fireEvent.change(box, { target: { value: '补充：只要近一个月' } })
    fireEvent.keyDown(box, { key: 'Enter' })
    expect(copilotState.steer).toHaveBeenCalledWith('补充：只要近一个月')
    expect(copilotState.send).not.toHaveBeenCalled()
    container.remove()
  })

  it('流式中输入文本时出现「插话」与「追问」按钮，点击分别调用 steer / followUp 并清空输入', () => {
    copilotState.streaming = true
    const { container } = renderComposer({ steerEnabled: true })
    const box = within(container).getByRole('textbox') as HTMLTextAreaElement
    // 空输入时不展示
    expect(within(container).queryByRole('button', { name: '追问' })).toBeNull()

    fireEvent.change(box, { target: { value: '顺便查一下类似判例' } })
    fireEvent.click(within(container).getByRole('button', { name: '追问' }))
    expect(copilotState.followUp).toHaveBeenCalledWith('顺便查一下类似判例')
    expect(box.value).toBe('')

    fireEvent.change(box, { target: { value: '先聚焦违约金' } })
    fireEvent.click(within(container).getByRole('button', { name: '插话' }))
    expect(copilotState.steer).toHaveBeenCalledWith('先聚焦违约金')
    expect(box.value).toBe('')
    container.remove()
  })

  it('steerEnabled=false 时流式中不显示「插话」与「追问」按钮', () => {
    copilotState.streaming = true
    const { container } = renderComposer({ steerEnabled: false })
    const box = within(container).getByRole('textbox') as HTMLTextAreaElement
    fireEvent.change(box, { target: { value: '追问内容' } })
    expect(within(container).queryByRole('button', { name: '追问' })).toBeNull()
    expect(within(container).queryByRole('button', { name: '插话' })).toBeNull()
    container.remove()
  })

  it('流式中有已插话时显示计数与撤回按钮', () => {
    copilotState.streaming = true
    copilotState.queuedSteers = ['插话一', '插话二']
    const { container } = renderComposer()
    expect(container.textContent).toContain('已插话 2 条')
    fireEvent.click(within(container).getByRole('button', { name: '撤回插话' }))
    expect(copilotState.revokeQueuedSteers).toHaveBeenCalled()
    container.remove()
  })

  it('后台运行模式：提交走 submitTask 并自动退出模式', () => {
    const { container } = renderComposer()
    const toggle = within(container).getByRole('button', { name: '切换为后台运行' })
    fireEvent.click(toggle)
    const box = within(container).getByRole('textbox') as HTMLTextAreaElement
    expect(box.placeholder).toContain('后台运行')
    fireEvent.change(box, { target: { value: '梳理本案材料' } })
    fireEvent.click(within(container).getByRole('button', { name: '提交后台任务' }))
    expect(copilotState.submitTask).toHaveBeenCalledWith('梳理本案材料')
    expect(copilotState.send).not.toHaveBeenCalled()
    // 提交后模式自动退出，下一次输入回到常规发送
    expect(box.placeholder).not.toContain('后台运行')
    container.remove()
  })

  it('非流式时发送按钮在空输入下禁用', () => {
    const { container } = renderComposer()
    const btn = within(container).getByRole('button', { name: '发送' }) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
    container.remove()
  })

  it('有待发附件时发送按钮可用，chip 可移除（P1-11）', () => {
    copilotState.pendingFiles = [new File(['x'], '合同.pdf', { type: 'application/pdf' })]
    const { container } = renderComposer()
    const btn = within(container).getByRole('button', { name: '发送' }) as HTMLButtonElement
    expect(btn.disabled).toBe(false)
    expect(container.textContent).toContain('合同.pdf')
    fireEvent.click(within(container).getByRole('button', { name: '移除附件 合同.pdf' }))
    expect(copilotState.removeAttachmentFile).toHaveBeenCalledWith(0)
    container.remove()
  })

  it('回形针按钮可点（选择文件入口）', () => {
    const { container } = renderComposer()
    expect(within(container).getByRole('button', { name: '添加附件' })).toBeTruthy()
    container.remove()
  })
})

describe('Composer `/` 命令菜单', () => {
  it('`/` 打开菜单并列出技能与命令，Enter 补全技能前缀', async () => {
    const { container } = renderComposer()
    const box = within(container).getByRole('textbox') as HTMLTextAreaElement
    fireEvent.change(box, { target: { value: '/' } })
    // react-query 异步取技能清单后菜单出现（wait 到技能项渲染为止）
    await waitFor(() => expect(within(container).getByRole('listbox').textContent).toContain('/skill:web-research'))
    const menu = within(container).getByRole('listbox')
    expect(within(menu).getAllByRole('option').length).toBeGreaterThan(1)
    // 移到第一个技能按 Enter：不发送消息、文本被替换为 /skill: 前缀
    fireEvent.keyDown(box, { key: 'ArrowDown' })
    fireEvent.keyDown(box, { key: 'ArrowDown' }) // 移到第一个技能
    fireEvent.keyDown(box, { key: 'Enter' })
    expect(copilotState.send).not.toHaveBeenCalled()
    expect(box.value.startsWith('/skill:')).toBe(true)
    container.remove()
  })

  it('过滤匹配技能名，Tab 同样生效', async () => {
    const { container } = renderComposer()
    const box = within(container).getByRole('textbox') as HTMLTextAreaElement
    fireEvent.change(box, { target: { value: '/deadline' } })
    await waitFor(() => expect(within(container).getByRole('listbox').textContent).toContain('/skill:deadline-queries'))
    const menu = within(container).getByRole('listbox')
    expect(menu.textContent).not.toContain('web-research')
    fireEvent.keyDown(box, { key: 'Tab' })
    expect(box.value.startsWith('/skill:deadline-queries')).toBe(true)
    container.remove()
  })

  it('按中文名搜技能：主文案是 title，副文案带 /skill: 命令名', async () => {
    const { container } = renderComposer()
    const box = within(container).getByRole('textbox') as HTMLTextAreaElement
    fireEvent.change(box, { target: { value: '/核对' } })
    // 清单是异步拉的：等技能项真渲染出来（空清单时也会渲染「无匹配命令」的 listbox）
    await waitFor(() => expect(within(container).getByRole('listbox').textContent).toContain('我的核对清单'))
    const menu = within(container).getByRole('listbox')
    // 中文名能搜到，但真正要敲的命令名不能藏起来
    expect(menu.textContent).toContain('/skill:my-checklist')
    container.remove()
  })

  it('Esc 关闭菜单，同查询词不再弹出', async () => {
    const { container } = renderComposer()
    const box = within(container).getByRole('textbox') as HTMLTextAreaElement
    fireEvent.change(box, { target: { value: '/' } })
    await act(async () => {})
    fireEvent.keyDown(box, { key: 'Escape' })
    expect(within(container).queryByRole('listbox')).toBeNull()
    container.remove()
  })

  it('无会话时 compact 禁用且 Enter 不触发动作；有会话时触发压缩并清空输入', async () => {
    const { container } = renderComposer()
    const box = within(container).getByRole('textbox') as HTMLTextAreaElement
    fireEvent.change(box, { target: { value: '/compact' } })
    await act(async () => {})
    const menu = within(container).getByRole('listbox')
    expect(menu.textContent).toContain('先开始对话')
    fireEvent.keyDown(box, { key: 'Enter' })
    expect(copilotState.compactContext).not.toHaveBeenCalled()
    expect(box.value).toBe('/compact')
    container.remove()

    // 有会话（且已有消息）时命令可用
    copilotState.sessionId = 's-1'
    copilotState.messages = [{ id: 'db-1' }]
    const second = renderComposer()
    const box2 = within(second.container).getByRole('textbox') as HTMLTextAreaElement
    fireEvent.change(box2, { target: { value: '/compact' } })
    await act(async () => {})
    fireEvent.keyDown(box2, { key: 'Enter' })
    expect(copilotState.compactContext).toHaveBeenCalled()
    expect(box2.value).toBe('')
    second.container.remove()
  })

  it('输入 `/管理` 选中 manage-skills：清空输入并打开技能抽屉', async () => {
    const { container } = renderComposer()
    const box = within(container).getByRole('textbox') as HTMLTextAreaElement
    fireEvent.change(box, { target: { value: '/管理' } })
    const menu = await within(container).findByRole('listbox')
    expect(menu.textContent).toContain('/manage-skills')
    fireEvent.keyDown(box, { key: 'Enter' })
    expect(openDrawerSpy).toHaveBeenCalled()
    // 命令只弹抽屉，不往草稿里写命令文本、也不发送
    expect(box.value).toBe('')
    expect(copilotState.send).not.toHaveBeenCalled()
    container.remove()
  })

  it('已停用技能不出现在菜单里', async () => {
    const { container } = renderComposer()
    fireEvent.change(within(container).getByRole('textbox'), { target: { value: '/' } })
    await act(async () => {})
    expect(container.textContent).not.toContain('disabled-skill')
    container.remove()
  })
})

describe('Composer 上下文水位', () => {
  it('水位已知时显示百分比，≥80% 不再额外强调（样式交给 CSS）', () => {
    copilotState.contextUsage = { used: 65536, total: 131072 }
    const { container } = renderComposer()
    expect(container.textContent).toContain('上下文 50%')
    container.remove()
  })

  it('水位未知（null）时隐藏显示', () => {
    const { container } = renderComposer()
    expect(container.textContent).not.toContain('上下文')
    container.remove()
  })

  it('压缩中显示「正在压缩上下文…」', () => {
    copilotState.compacting = true
    copilotState.contextUsage = { used: 1, total: 2 }
    const { container } = renderComposer()
    expect(container.textContent).toContain('正在压缩上下文…')
    expect(container.textContent).not.toContain('上下文 50%')
    container.remove()
  })

  it('compactionEnabled && hasSession && !streaming 时点击水位按钮触发 compactContext', () => {
    copilotState.sessionId = 's-1'
    copilotState.streaming = false
    copilotState.contextUsage = { used: 65536, total: 131072 }
    const { container } = renderComposer({ compactionEnabled: true })
    const btn = within(container).getByRole('button', { name: '上下文 50%' })
    fireEvent.click(btn)
    expect(copilotState.compactContext).toHaveBeenCalledTimes(1)
    container.remove()
  })

  it('compactionEnabled=false 时水位不可点击且 `/` 菜单隐藏 compact', async () => {
    copilotState.sessionId = 's-1'
    copilotState.messages = [{ id: 'db-1' }]
    copilotState.contextUsage = { used: 65536, total: 131072 }
    const { container } = renderComposer({ compactionEnabled: false })
    expect(within(container).queryByRole('button', { name: '上下文 50%' })).toBeNull()
    expect(container.textContent).toContain('上下文 50%')

    const box = within(container).getByRole('textbox') as HTMLTextAreaElement
    fireEvent.change(box, { target: { value: '/compact' } })
    await act(async () => {})
    expect(within(container).getByRole('listbox').textContent).not.toContain('压缩上下文')
    container.remove()
  })
})

/**
 * 窄容器布局（手机 390px / 桌面面板拖到最小 420px）：工具条不再抢输入框的宽度。
 *
 * 这里断言的是**排法契约**而不是像素（jsdom 不做布局）：输入区自己带 `@container`，
 * 窄档用 order/basis 把「输入框 + 发送钮」排第一排、工具条整排挪到第二排，宽档
 * （`@min-[480px]`）全部复位成原来的一行。回归时先看这几个类还在不在，再去浏览器
 * 里量。为什么不用视口媒体查询：面板可以拖窄，`sm:` 量不到它。
 */
describe('Composer 窄容器布局', () => {
  it('输入区自带容器查询上下文（阈值量的是输入区净宽，不是视口）', () => {
    const { container } = renderComposer()
    const root = container.firstElementChild as HTMLElement
    expect(root.className).toContain('@container')
    container.remove()
  })

  it('输入框与发送钮同一排、工具条整排换到下一排（窄档）', () => {
    const { container } = renderComposer()
    const box = within(container).getByRole('textbox').parentElement as HTMLElement
    // 不换行就没有第二排，工具条会继续跟输入框抢宽度
    expect(box.className).toContain('flex-wrap')

    const textarea = within(container).getByRole('textbox')
    expect(textarea.className).toContain('order-1')
    expect(textarea.className).toContain('@min-[480px]:order-none')

    const send = within(container).getByRole('button', { name: '发送' }).parentElement as HTMLElement
    expect(send.className).toContain('order-2')

    const toolbar = container.querySelector('[data-composer-toolbar]') as HTMLElement
    expect(toolbar.className).toContain('order-3')
    // basis-full = 整排占满一行（这一条才是「工具条换行」的关键）
    expect(toolbar.className).toContain('basis-full')
    // 宽档复位：不占满行、回到 DOM 顺序（工具条在最前）
    expect(toolbar.className).toContain('@min-[480px]:basis-auto')
    expect(toolbar.className).toContain('@min-[480px]:order-none')
    container.remove()
  })

  it('窄档图标按钮放到 32px 触摸目标，宽档回落 28px', () => {
    const { container } = renderComposer()
    const clock = within(container).getByRole('button', { name: '切换为后台运行' })
    expect(clock.className).toContain('h-8')
    expect(clock.className).toContain('@min-[480px]:h-7')
    container.remove()
  })

  it('底栏统计组在窄档独占一行（免责声明不被挤成半句）', () => {
    copilotState.contextUsage = { used: 65536, total: 131072 }
    const { container } = renderComposer()
    const footer = container.querySelector('[data-composer-footer]') as HTMLElement
    expect(footer.className).toContain('flex-wrap')
    const stats = footer.lastElementChild as HTMLElement
    expect(stats.className).toContain('basis-full')
    expect(stats.className).toContain('@min-[480px]:basis-auto')
    container.remove()
  })
})
