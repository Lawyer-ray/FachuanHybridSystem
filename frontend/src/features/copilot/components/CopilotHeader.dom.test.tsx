// @vitest-environment jsdom
/**
 * CopilotHeader（jsdom）：把 header 从 CopilotPanel 拆出后最容易漂的接线。
 *
 * 拆组件时只有两类错误会静默发生：回调接错（点了没反应 / 关错东西）和条件
 * 渲染漏传（按钮该出现时没出现）。所以断言都落在「点了调到谁」与「什么状态
 * 显示什么」上，不测样式。
 *
 * 另有一组与本次需求直接相关：header 里的后端**只可以是后缀**——已有会话时是
 * 标题后面的弱化文本（看着不可点，就不是假按钮）；新对话态**一个后端控件都
 * 没有**，选谁归输入区的 AnswerAgentMenu，两处可选必然不一致（真实反馈：
 * 「还是有两个地方可以选呀」）。而「为什么不能中途换」只活在「新对话」的
 * tooltip 里。
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render as rtlRender, screen } from '@testing-library/react'
import type { ReactElement } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

// 收件人 chip（RecipientMenu）的 Bot 清单：header 里唯一的 react-query 查询。
// 这条 mock 只负责让它不真的打网络；断言不依赖清单内容（chip 在清单没到时只说范围）。
vi.mock('../bot-api', () => ({ fetchBots: vi.fn().mockResolvedValue([]) }))

// header 只从 store 读清单（已建会话的后端显示名）；选谁不在 header 里
const storeMock = vi.hoisted(() => ({
  // 模型记忆：切会话时装回本地选择、用服务端 llm_model 兜底（见 store/answers.ts）
  hydrateAnswerSelection: vi.fn(),
  seedAnswerModel: vi.fn(),
  backends: [] as Array<{
    kind: string
    label: string
    description: string
    available: boolean
    reason: string
    capabilities: Record<string, boolean>
  }>,
}))

vi.mock('../store', () => ({
  useCopilot: (sel: (s: typeof storeMock) => unknown) => sel(storeMock),
}))

import { CopilotHeader, type CopilotHeaderProps } from './CopilotHeader'

/**
 * 渲染包一层 QueryClient：header 现在总挂着一枚收件人 chip，而它要读 Bot 清单——
 * 真实宿主（抽屉 / 独立页）本来就在 main.tsx 的 QueryClientProvider 之下。
 *
 * 只是把 `render` 换个名字再补一个 wrapper，**不动任何既有断言**。
 */
function render(ui: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return rtlRender(ui, {
    wrapper: ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  })
}

/** 默认值 = 普通对话、无业务范围、窄屏（不可并排）、无模型 */
function makeProps(overrides: Partial<CopilotHeaderProps> = {}): CopilotHeaderProps {
  return {
    railVisible: true,
    onToggleRail: vi.fn(),
    context: null,
    onExitContext: vi.fn(),
    treeDrawerOpen: false,
    onToggleTreeDrawer: vi.fn(),
    dockCapable: false,
    docked: false,
    currentTitle: '',
    currentModel: '',
    currentAgentKind: null,
    onNewSession: vi.fn(),
    onClose: vi.fn(),
    ...overrides,
  }
}

/** 每个用例都从同一份清单出发：「清单没拉到」那条会把它置空 */
beforeEach(() => {
  storeMock.backends = [
    { kind: 'pi', label: 'Pi', description: '', available: true, reason: '', capabilities: {} },
    { kind: 'dsh', label: 'DeepSeek Harness', description: '', available: true, reason: '', capabilities: {} },
  ]
})

describe('CopilotHeader：标题与开关', () => {
  it('无标题无上下文时显示默认「Bot」', () => {
    render(<CopilotHeader {...makeProps()} />)
    expect(screen.getByText('Bot')).toBeTruthy()
  })

  it('有会话标题时显示标题；业务范围内显示范围名', () => {
    render(<CopilotHeader {...makeProps({ context: { origin: 'case', refId: 7, title: '张三诉李四' } })} />)
    expect(screen.getByText('Bot · 张三诉李四')).toBeTruthy()
    // 收件人 chip：范围名 + （没绑 Bot 时只有）范围名，可点开弹层
    expect(screen.getByRole('button', { name: /收件人：本案/ })).toBeTruthy()
  })

  it('「退出业务范围」已从 chip 移进弹层：chip 只开关弹层，不会一点就退出案件', () => {
    const props = makeProps({ context: { origin: 'case', refId: 7, title: '张三诉李四' } })
    render(<CopilotHeader {...props} />)
    const chip = screen.getByRole('button', { name: /收件人：本案/ })
    fireEvent.click(chip)
    // 点 chip 本身不应退出范围（旧版两个语义挤在一枚控件上，是真实被误点的地方）
    expect(props.onExitContext).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: /退出业务范围/ }))
    expect(props.onExitContext).toHaveBeenCalledTimes(1)
  })

  it('全局（无业务范围）时不渲染收件人 chip —— 新会话用谁仍只由输入区决定', () => {
    render(<CopilotHeader {...makeProps()} />)
    expect(screen.queryByRole('button', { name: /收件人：/ })).toBeNull()
  })

  it('会话栏开关回调接的是 onToggleRail', () => {
    const props = makeProps()
    render(<CopilotHeader {...props} />)
    fireEvent.click(screen.getByRole('button', { name: /收起会话栏/ }))
    expect(props.onToggleRail).toHaveBeenCalledTimes(1)
  })

  it('「新对话」与「收起面板」各自只调自己的回调', () => {
    const props = makeProps()
    render(<CopilotHeader {...props} />)
    fireEvent.click(screen.getByRole('button', { name: /新对话/ }))
    expect(props.onNewSession).toHaveBeenCalledTimes(1)
    expect(props.onClose).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: '收起 Bot' }))
    expect(props.onClose).toHaveBeenCalledTimes(1)
    expect(props.onNewSession).toHaveBeenCalledTimes(1)
  })
})

describe('CopilotHeader：条件渲染', () => {
  it('目录树按钮只在合同范围内出现', () => {
    const { unmount } = render(<CopilotHeader {...makeProps({ context: { origin: 'case', refId: 1, title: '某案' } })} />)
    expect(screen.queryByRole('button', { name: /合同材料目录/ })).toBeNull()
    unmount()

    render(<CopilotHeader {...makeProps({ context: { origin: 'contract', refId: 2, title: '某合同' } })} />)
    expect(screen.getByRole('button', { name: /合同材料目录/ })).toBeTruthy()
  })

  it('不传 onClose 时不渲染收起钮（独立页 AssistantPage 没有收起语义）', () => {
    render(<CopilotHeader {...makeProps({ onClose: undefined })} />)
    expect(screen.queryByRole('button', { name: '收起 Bot' })).toBeNull()
    // 其余开关照旧：会话栏 / 新对话仍在位
    expect(screen.getByRole('button', { name: /收起会话栏/ })).toBeTruthy()
    expect(screen.getByRole('button', { name: /新对话/ })).toBeTruthy()
  })

  it('并排按钮要同时满足「可并排」与「有回调」', () => {
    const { unmount } = render(<CopilotHeader {...makeProps({ dockCapable: false, onDockToggle: vi.fn() })} />)
    expect(screen.queryByRole('button', { name: /并排模式/ })).toBeNull()
    unmount()

    const props = makeProps({ dockCapable: true, onDockToggle: vi.fn() })
    render(<CopilotHeader {...props} />)
    fireEvent.click(screen.getByRole('button', { name: /并排模式/ }))
    expect(props.onDockToggle).toHaveBeenCalledTimes(1)
  })

  it('模型标签只在会话有模型时出现', () => {
    const { unmount } = render(<CopilotHeader {...makeProps()} />)
    expect(screen.queryByText('qwen-max')).toBeNull()
    unmount()

    render(<CopilotHeader {...makeProps({ currentModel: 'qwen-max' })} />)
    expect(screen.getByText('qwen-max')).toBeTruthy()
  })
})

describe('CopilotHeader：agent 后端入口', () => {
  /** 标题后缀是纯文本节点（不是按钮、不可点） */
  const titleSuffix = () => screen.getByText(/^· /).textContent

  it('新对话态没有任何后端选择控件（新会话用谁只由输入区的 AnswerAgentMenu 决定）', () => {
    render(<CopilotHeader {...makeProps({ currentAgentKind: null })} />)

    // 没有下拉、没有列表、没有「后端：…」之类的按钮，也没有标题后缀
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(screen.queryByRole('button', { name: /后端/ })).toBeNull()
    expect(screen.queryByText(/^· /)).toBeNull()
    expect(screen.getByText('Bot')).toBeTruthy()
    // header 自己的按钮照旧在位：删掉的只是后端选择器
    expect(screen.getByRole('button', { name: /新对话/ })).toBeTruthy()
    expect(screen.getByRole('button', { name: /收起会话栏/ })).toBeTruthy()
  })

  it('已有会话时后端名做标题后缀：可见、弱化、不是按钮', () => {
    render(<CopilotHeader {...makeProps({ currentAgentKind: 'dsh' })} />)

    // 无标题会话 → 「Bot · <后端名>」
    expect(screen.getByText('Bot')).toBeTruthy()
    expect(titleSuffix()).toBe('· DeepSeek Harness')
    // 后端名不能是可点的假按钮：没有下拉，也没有任何「本会话使用…」的按钮
    expect(screen.queryByRole('button', { name: /后端：/ })).toBeNull()
    expect(screen.queryByRole('button', { name: /本会话使用/ })).toBeNull()
    expect(screen.queryByRole('listbox')).toBeNull()
  })

  it('既有会话标题又有后端时：标题后跟后端后缀', () => {
    render(<CopilotHeader {...makeProps({ currentAgentKind: 'pi', currentTitle: '合同违约分析' })} />)

    expect(screen.getByText('合同违约分析')).toBeTruthy()
    expect(titleSuffix()).toBe('· Pi')
  })

  it('业务范围内也带后端后缀（后端名在哪个宿主/范围子下都看得见）', () => {
    render(
      <CopilotHeader
        {...makeProps({ currentAgentKind: 'dsh', context: { origin: 'case', refId: 7, title: '张三诉李四' } })}
      />,
    )

    expect(screen.getByText('Bot · 张三诉李四')).toBeTruthy()
    expect(titleSuffix()).toBe('· DeepSeek Harness')
  })

  it('后端清单没拉到时后缀显示 kind 原文（不显示空白）', () => {
    storeMock.backends = []
    render(<CopilotHeader {...makeProps({ currentAgentKind: 'dsh' })} />)

    expect(titleSuffix()).toBe('· dsh')
  })

  it('「新对话」的 tooltip 承担「为什么不能中途换后端」（解释不靠只能弹一句的假按钮）', () => {
    render(<CopilotHeader {...makeProps({ currentAgentKind: 'dsh' })} />)

    expect(screen.getByRole('button', { name: /新对话/ }).getAttribute('title')).toBe(
      '需要换后端请新建对话——后端在建会话时确定，中途更换会丢失上下文',
    )
  })
})

describe('CopilotHeader：全屏入口', () => {
  // 顶栏左侧导航里也有一个叫「Bot」的入口，但那是跳到 /bot 新页面；
  // 顶栏右侧同名按钮开的是抽屉。两个入口同名，用户点了右边的就以为「跳转坏了」
  // （真实反馈）。所以抽屉头部必须有一个明确的「全屏」钮。
  it('传了 onExpand 才渲染全屏钮，点击回调它', () => {
    const onExpand = vi.fn()
    render(<CopilotHeader {...makeProps({ onExpand })} />)

    const button = screen.getByLabelText('在全屏窗口中打开 Bot')
    button.click()

    expect(onExpand).toHaveBeenCalledTimes(1)
  })

  it('没传 onExpand 时不渲染（独立页自己就是全屏，再放一个没意义）', () => {
    render(<CopilotHeader {...makeProps()} />)

    expect(screen.queryByLabelText('在全屏窗口中打开 Bot')).toBeNull()
  })
})
