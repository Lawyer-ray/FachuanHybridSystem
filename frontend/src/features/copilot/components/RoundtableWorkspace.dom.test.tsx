// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { KnowledgeBaseOut } from '../kb-types'
import { useCopilot } from '../store'
import type { BotOut } from '../types'
import { BotTeamDialog } from './BotTeamDialog'
import { KnowledgeBaseDialog } from './kb/KnowledgeBaseDialog'
import { ProfessionalBots } from './ProfessionalBots'
import { CrossCritiquePanel } from './review/CrossCritiquePanel'

const kbMocks = vi.hoisted(() => ({
  fetchKnowledgeBases: vi.fn(),
  fetchExternalMcpServers: vi.fn(),
  createKnowledgeBase: vi.fn(),
  deleteKnowledgeBase: vi.fn(),
  fetchKnowledgeDocuments: vi.fn(),
  addKnowledgeTextDocument: vi.fn(),
  uploadKnowledgeDocument: vi.fn(),
  deleteKnowledgeDocument: vi.fn(),
  searchKnowledgeBases: vi.fn(),
}))

const teamMocks = vi.hoisted(() => ({
  fetchBotTeams: vi.fn(),
  createBotTeam: vi.fn(),
  deleteBotTeam: vi.fn(),
}))

const critiqueMocks = vi.hoisted(() => ({
  fetchCrossCritique: vi.fn(),
  runCrossCritique: vi.fn(),
}))

vi.mock('../kb-api', () => ({
  KBS_QUERY_KEY: ['agent', 'knowledge-bases'],
  ...kbMocks,
}))

vi.mock('../team-api', () => ({
  BOT_TEAMS_QUERY_KEY: ['agent', 'bot-teams'],
  ...teamMocks,
}))

const botMocks = vi.hoisted(() => ({
  fetchBots: vi.fn(),
}))

vi.mock('../bot-api', () => ({
  ...botMocks,
}))

vi.mock('../critique-api', () => ({
  ...critiqueMocks,
}))

vi.mock('sonner', () => ({
  toast: { success: vi.fn(), error: vi.fn() },
}))

const docKb: KnowledgeBaseOut = {
  kb_id: 'kb-doc-1',
  name: '建工判例私有库',
  description: '本所胜诉判例',
  kb_type: 'documents',
  scope: 'lawyer',
  is_builtin: false,
  builtin_key: '',
  mcp_server_id: null,
  mcp_server_title: '',
  tool_patterns: [],
  provider_hint: '',
  source_instructions: '',
  owner_id: 1,
  document_count: 1,
  chunk_count: 3,
  created_at: '',
  updated_at: '',
}

const mcpKb: KnowledgeBaseOut = {
  kb_id: 'kb-mcp-1',
  name: '北大法宝（外部 MCP）',
  description: '法律检索外部数据源',
  kb_type: 'mcp_source',
  scope: 'law_firm',
  is_builtin: false,
  builtin_key: '',
  mcp_server_id: 'srv-1',
  mcp_server_title: '北大法宝服务',
  tool_patterns: ['mcp__ext_pkulaw__*'],
  provider_hint: 'pkulaw',
  source_instructions: '优先引用北大法宝案号',
  owner_id: 1,
  document_count: 0,
  chunk_count: 0,
  created_at: '',
  updated_at: '',
}

const sampleBots: BotOut[] = [
  {
    bot_id: 'bot-1',
    name: '威科主审',
    agent_kind: 'pi',
    model: 'claude-sonnet',
    scope_origin: 'global',
    scope_ref_id: null,
    scope_title: '全局',
    approval_tier: 'ask_risky',
    instructions: '',
    skills: [],
    stage_role: 'producer',
    knowledge_scope: '',
    knowledge_base_ids: ['kb-mcp-1'],
    default_rubric_id: '',
    is_builtin: false,
    created_at: '',
  },
  {
    bot_id: 'bot-2',
    name: '独立质检官',
    agent_kind: 'pi',
    model: 'gemini-pro',
    scope_origin: 'global',
    scope_ref_id: null,
    scope_title: '全局',
    approval_tier: 'ask_risky',
    instructions: '',
    skills: [],
    stage_role: 'reviewer',
    knowledge_scope: '',
    knowledge_base_ids: [],
    default_rubric_id: 'contract_answer_v1',
    is_builtin: false,
    created_at: '',
  },
]

function wrap(node: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>)
}

afterEach(() => {
  vi.clearAllMocks()
})

describe('KnowledgeBaseDialog 与 KnowledgeBaseDocPane', () => {
  it('支持查看私有库与 MCP 源、粘贴/上传/删除文档、召回测试及新建/删除知识库', async () => {
    kbMocks.fetchKnowledgeBases.mockResolvedValue([docKb, mcpKb])
    kbMocks.fetchExternalMcpServers.mockResolvedValue([{ id: 'srv-1', name: 'pkulaw', title: '北大法宝' }])
    kbMocks.fetchKnowledgeDocuments.mockResolvedValue([
      { doc_id: 'd1', kb_id: 'kb-doc-1', title: '解释五', source_filename: '', char_count: 120, chunk_count: 2, created_at: '' },
    ])
    kbMocks.addKnowledgeTextDocument.mockResolvedValue({
      doc_id: 'd2', kb_id: 'kb-doc-1', title: '新条文', source_filename: '', char_count: 50, chunk_count: 1, created_at: '',
    })
    kbMocks.uploadKnowledgeDocument.mockResolvedValue({
      doc_id: 'd3', kb_id: 'kb-doc-1', title: 'case.pdf', source_filename: 'case.pdf', char_count: 200, chunk_count: 4, created_at: '',
    })
    kbMocks.deleteKnowledgeDocument.mockResolvedValue({ ok: true })
    kbMocks.searchKnowledgeBases.mockResolvedValueOnce([
      { kb_id: 'kb-doc-1', kb_name: '建工判例私有库', doc_id: 'd1', doc_title: '解释五', chunk_index: 0, content: '违约金条款', score: 0.92 },
    ]).mockResolvedValueOnce([])
    kbMocks.createKnowledgeBase.mockResolvedValue({ ...mcpKb, kb_id: 'kb-new', name: '天眼查源' })
    kbMocks.deleteKnowledgeBase.mockResolvedValue({ ok: true })

    wrap(<KnowledgeBaseDialog open onClose={vi.fn()} />)

    expect(await screen.findByText('解释五')).toBeTruthy()
    // 粘贴文本入库
    fireEvent.change(screen.getByPlaceholderText(/文档标题/), { target: { value: '新条文' } })
    fireEvent.change(screen.getByPlaceholderText(/粘贴正文/), { target: { value: '违约金最高不超过损失 30%' } })
    fireEvent.click(screen.getByRole('button', { name: '写入并切片' }))
    await waitFor(() => expect(kbMocks.addKnowledgeTextDocument).toHaveBeenCalledWith('kb-doc-1', {
      title: '新条文',
      content: '违约金最高不超过损失 30%',
    }))

    // 上传文件
    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement
    fireEvent.change(fileInput, { target: { files: [new File(['pdf'], 'case.pdf', { type: 'application/pdf' })] } })
    await waitFor(() => expect(kbMocks.uploadKnowledgeDocument).toHaveBeenCalled())

    // 删除文档
    fireEvent.click(screen.getByTitle('删除文档'))
    await waitFor(() => expect(kbMocks.deleteKnowledgeDocument).toHaveBeenCalledWith('kb-doc-1', 'd1'))

    // 召回测试（命中 + 未命中）
    const searchInput = screen.getByPlaceholderText(/输入关键词测试该知识库召回/)
    fireEvent.change(searchInput, { target: { value: '违约金' } })
    fireEvent.keyDown(searchInput, { key: 'Enter' })
    expect(await screen.findByText(/违约金条款/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /测试召回/ }))
    expect(await screen.findByText('未命中相关切片')).toBeTruthy()

    // 切换到 MCP 源查看详情
    fireEvent.click(screen.getByRole('button', { name: /北大法宝（外部 MCP）/ }))
    expect(await screen.findByText('mcp__ext_pkulaw__*')).toBeTruthy()
    expect(screen.getByText('优先引用北大法宝案号')).toBeTruthy()

    // 删除自定义数据源
    fireEvent.click(screen.getByTitle('删除数据源'))
    await waitFor(() => expect(kbMocks.deleteKnowledgeBase).toHaveBeenCalledWith('kb-mcp-1'))

    // 新建外部 MCP 源
    fireEvent.click(screen.getByRole('button', { name: /新建知识库/ }))
    fireEvent.click(screen.getByRole('button', { name: /外部数据库/ }))
    fireEvent.change(screen.getByPlaceholderText(/北大法宝（外部 MCP）/), { target: { value: '天眼查源' } })
    fireEvent.change(screen.getByPlaceholderText(/简述适用场景/), { target: { value: '尽调穿透' } })
    fireEvent.click(screen.getByLabelText('所内共享'))
    fireEvent.change(screen.getByPlaceholderText(/\*pkulaw\*/), { target: { value: '*tianyancha*' } })
    fireEvent.change(screen.getByPlaceholderText(/qichacha/), { target: { value: 'tianyancha' } })
    fireEvent.change(screen.getByPlaceholderText(/优先使用北大法宝/), { target: { value: '优先穿透股东' } })
    fireEvent.click(screen.getByRole('button', { name: '创建' }))
    await waitFor(() => expect(kbMocks.createKnowledgeBase).toHaveBeenCalledWith(expect.objectContaining({
      name: '天眼查源',
      kb_type: 'mcp_source',
      scope: 'law_firm',
      tool_patterns: ['*tianyancha*'],
      provider_hint: 'tianyancha',
    })))
  })
})

describe('BotTeamDialog', () => {
  it('展示并套用已有编组、删除编组及新建前店后厂编组', async () => {
    const existing = {
      team_id: 'team-1',
      name: '双库合同审查组',
      description: '生产+评审',
      producer_bot_ids: ['bot-1'],
      enable_cross_critique: true,
      reviewer_bot_ids: ['bot-2'],
      synthesizer_bot_id: '',
      rubric_id: 'contract_answer_v1',
      is_builtin: false,
      owner_id: 1,
      created_at: '',
      updated_at: '',
    }
    teamMocks.fetchBotTeams.mockResolvedValue([existing])
    teamMocks.deleteBotTeam.mockResolvedValue({ ok: true })
    teamMocks.createBotTeam.mockResolvedValue({ ...existing, team_id: 'team-2', name: '诉讼圆桌组' })
    const onApply = vi.fn()
    const onClose = vi.fn()

    wrap(<BotTeamDialog open onClose={onClose} bots={sampleBots} onApplyTeam={onApply} />)

    expect(await screen.findByText('双库合同审查组')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '套用' }))
    expect(onApply).toHaveBeenCalledWith(existing)

    fireEvent.click(screen.getByTitle('删除编组'))
    await waitFor(() => expect(teamMocks.deleteBotTeam).toHaveBeenCalledWith('team-1'))

    fireEvent.change(screen.getByPlaceholderText(/编组名/), { target: { value: '诉讼圆桌组' } })
    fireEvent.change(screen.getByPlaceholderText(/适用场景说明/), { target: { value: '庭审对抗' } })
    const checkboxes = screen.getAllByRole('checkbox')
    fireEvent.click(checkboxes[0]!) // producer bot-1
    fireEvent.click(checkboxes[3]!) // reviewer bot-2
    fireEvent.click(screen.getByRole('button', { name: '保存并套用编组' }))
    await waitFor(() => expect(teamMocks.createBotTeam).toHaveBeenCalledWith(expect.objectContaining({
      name: '诉讼圆桌组',
      producer_bot_ids: ['bot-1'],
      reviewer_bot_ids: ['bot-2'],
      enable_cross_critique: true,
    })))
  })
})

describe('CrossCritiquePanel', () => {
  it('少于 2 栏时不渲染；满 2 栏时加载/运行 1 轮匿名交叉质证并展示结构化结果与错误态', async () => {
    critiqueMocks.fetchCrossCritique.mockResolvedValue(null)
    const { container, rerender } = render(
      <CrossCritiquePanel sessionId="sess-1" turn={1} agents={['bot:1']} />,
    )
    expect(container.firstChild).toBeNull()

    critiqueMocks.runCrossCritique.mockResolvedValueOnce({
      critique_id: 'c1',
      session_id: 'sess-1',
      turn: 1,
      lanes: ['bot:1', 'bot:2'],
      summary: '2 栏完成 1 轮互评',
      created_at: '',
      entries: [
        {
          lane: 'bot:1',
          label: '威科主审',
          model: 'claude',
          consensus: '均认可违约事实',
          objections: '对方漏掉地方高院纪要',
          revision: '补充银行流水证据',
          error: '',
        },
        {
          lane: 'bot:2',
          label: '北大法宝审员',
          model: 'gemini',
          consensus: '',
          objections: '',
          revision: '',
          error: '上游超时',
        },
      ],
    })

    rerender(<CrossCritiquePanel sessionId="sess-1" turn={1} agents={['bot:1', 'bot:2']} />)
    const input = await screen.findByPlaceholderText(/指定质证焦点/)
    fireEvent.change(input, { target: { value: '重点核查违约金' } })
    fireEvent.click(screen.getByTestId('cross-critique-run'))

    expect(await screen.findByText('2 栏完成 1 轮互评')).toBeTruthy()
    expect(screen.getByText('对方漏掉地方高院纪要')).toBeTruthy()
    expect(screen.getByText('上游超时')).toBeTruthy()
    expect(critiqueMocks.runCrossCritique).toHaveBeenCalledWith('sess-1', {
      turn: 1,
      agents: ['bot:1', 'bot:2'],
      round_focus: '重点核查违约金',
    })

    // 失败分支覆盖
    critiqueMocks.runCrossCritique.mockRejectedValueOnce(new Error('network down'))
    fireEvent.click(screen.getByTestId('cross-critique-run'))
    await waitFor(() => expect(critiqueMocks.runCrossCritique).toHaveBeenCalledTimes(2))
  })
})

describe('ProfessionalBots 工作区条', () => {
  it('支持展开抽屉、错误重试、单兵选择、前店后厂编组套用、多 Bot 自由勾选及打开弹窗', async () => {
    useCopilot.setState({
      sessionId: 'sess-1',
      selectedBotId: null,
      answerAgents: [],
      roundtableBots: [],
      activeTeamId: null,
      activeTeamReviewerIds: [],
    })
    botMocks.fetchBots.mockRejectedValueOnce(new Error('fail')).mockResolvedValue(sampleBots)
    kbMocks.fetchKnowledgeBases.mockResolvedValue([docKb, mcpKb])
    teamMocks.fetchBotTeams.mockResolvedValue([
      {
        team_id: 'team-1',
        name: '双库合同审查组',
        description: '',
        producer_bot_ids: ['bot-1'],
        enable_cross_critique: true,
        reviewer_bot_ids: ['bot-2'],
        synthesizer_bot_id: '',
        rubric_id: 'contract_answer_v1',
        is_builtin: false,
        owner_id: 1,
        created_at: '',
        updated_at: '',
      },
    ])
    const onSelectBot = vi.fn()
    const onCreateBot = vi.fn()

    wrap(<ProfessionalBots recipient={{ onSelectBot, onCreateBot } as never} />)

    fireEvent.click(screen.getByRole('button', { name: /Bot 协作与知识库/ }))
    fireEvent.click(await screen.findByRole('button', { name: /清单加载失败，重试/ }))
    expect(await screen.findByText('双库合同审查组（1）')).toBeTruthy()

    // 套用编组 -> 展示生产车间与评审质控胶囊条
    fireEvent.click(screen.getByRole('button', { name: '双库合同审查组（1）' }))
    expect(await screen.findByText(/前店后厂编组 · 双库合同审查组/)).toBeTruthy()
    expect(screen.getAllByText(/独立质检官/).length).toBeGreaterThanOrEqual(1)

    // 自由勾选取消再重选，退出编组
    const boxes = screen.getAllByRole('checkbox')
    fireEvent.click(boxes[1]!)
    fireEvent.click(screen.getByRole('button', { name: /退出编组/ }))
    expect(useCopilot.getState().roundtableBots).toEqual([])

    // 单兵选择与打开弹窗按钮
    fireEvent.change(screen.getByLabelText('专业 Bot'), { target: { value: 'bot-1' } })
    expect(onSelectBot).toHaveBeenCalledWith('bot-1')

    useCopilot.setState({ selectedBotId: 'bot-1', answerAgents: ['pi'] })
    fireEvent.click(screen.getByTestId('open-kb-dialog'))
    expect(await screen.findByText('知识库与数据源中心')).toBeTruthy()
    fireEvent.click(screen.getByTestId('open-team-dialog'))
    expect(await screen.findByText('前店后厂 · Bot 协作编组')).toBeTruthy()
  })
})
