// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { historyToMessages } from '../domain/transcript'
import { useCopilot } from '../store'
import { dispatchAgentEvent, type StreamHandlers } from '../streaming'
import type { WorkReport } from '../types'
import { BotWizardDialog } from './BotWizardDialog'
import { Bubble } from './message/Bubble'

const mocks = vi.hoisted(() => ({ createBot: vi.fn(), ticket: vi.fn() }))
vi.mock('../bot-api', () => ({ createBot: mocks.createBot }))
vi.mock('../skill-api', async (original) => ({
  ...await original<typeof import('../skill-api')>(),
  fetchAgentSkills: async () => ({ skills: [
    { key: 'builtin:h', enabled: true, effective: true, title: '核对原文' },
    { key: 'builtin:x', enabled: true, effective: false, title: '被遮蔽技能' },
  ] }),
}))
vi.mock('@/lib/download-ticket', () => ({
  hasTicket: () => true, withDownloadTicket: mocks.ticket,
}))

const session = '11111111-1111-4111-8111-111111111111'
const attachment = '22222222-2222-4222-8222-222222222222'
const report: WorkReport = {
  topic: '续封核对',
  steps: [{ label: '核对期限', state: 'check' }],
  quotes: [{ cite_no: 1, quote: '期限为一年' }],
  artifacts: [{ artifact_id: attachment, filename: '文书.docx', size: 36000 }],
  renewal: { dates: [], conflicts: ['冻结起止与期限冲突'], missing: ['applicant.name'], blocked: true, degraded: false },
}

afterEach(() => {
  useCopilot.setState({ sessionId: null, selectedBotId: null, backends: [], answerAgents: [], answerModels: {} })
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('Pydantic 专业工作', () => {
  it('新 Bot 的指令、有效技能随创建一起提交，不可选失效技能', async () => {
    useCopilot.setState({ backends: [{
      kind: 'pydantic-ai', label: 'Pydantic AI', available: true, reason: '', description: '', capabilities: { approval: true },
    }] })
    mocks.createBot.mockResolvedValue({ bot_id: 'test' })
    render(<QueryClientProvider client={new QueryClient()}>
      <BotWizardDialog open onCreated={vi.fn()} onClose={vi.fn()} />
    </QueryClientProvider>)
    fireEvent.click(screen.getByRole('radio', { name: 'Pydantic AI' }))
    fireEvent.click(screen.getByText('执行与续封'))
    fireEvent.click(await screen.findByLabelText('核对原文'))
    expect(screen.queryByText('被遮蔽技能')).toBeNull()
    fireEvent.change(screen.getByLabelText(/名字/), { target: { value: '执行' } })
    fireEvent.click(screen.getByRole('button', { name: '创建' }))
    await waitFor(() => expect(mocks.createBot).toHaveBeenCalledWith(expect.objectContaining({
      agent_kind: 'pydantic-ai', instructions: expect.stringContaining('冻结起止'), skills: ['builtin:h'],
    })))
  })

  it('选择收件人清理旧的逐栏覆盖，会话回填不清理', () => {
    useCopilot.setState({ sessionId: null, answerAgents: ['pi'], answerModels: { pi: 'test' } })
    useCopilot.getState().selectBot('first')
    expect(useCopilot.getState().answerAgents).toEqual([])
    expect(useCopilot.getState().answerModels).toEqual({})
    useCopilot.setState({ sessionId: session, answerAgents: ['pi'] })
    useCopilot.getState().selectBot('second')
    expect(useCopilot.getState().answerAgents).toEqual(['pi'])
  })

  it('实时活动按栏分发，旧格式或损坏的卡片不影响正文', () => {
    const onWork = vi.fn()
    const handlers = { onWork } as unknown as StreamHandlers
    const event = { type: 'activity' as const, agent: 'pydantic-ai', run_id: 'one', status: 'work', work: report }
    dispatchAgentEvent(event, handlers)
    expect(onWork).toHaveBeenCalledWith(report, { kind: 'pydantic-ai', runId: 'one' })
    dispatchAgentEvent({ ...event, work: { ...report, steps: [{ label: 'x', state: 'bad' as 'pending' }] } }, handlers)
    expect(onWork).toHaveBeenCalledTimes(1)
  })

  it('刷新后正文角标能打开附件，冲突和交付仍在，每次下载临时换票', async () => {
    useCopilot.setState({ sessionId: session })
    const [message] = historyToMessages([{
      message_id: 1, tool_name: '', created_at: '', role: 'assistant', content: '需复核[K1]。',
      metadata: { work: report, citations: [{
        cite_no: 1, name: '原件.pdf', kind: 'file', attachment_id: attachment, clause: '原件第 2 页', text: '期限为一年',
      }] },
    }])
    if (!message) throw new Error('缺少历史消息')
    render(<MemoryRouter><Bubble message={message} /></MemoryRouter>)
    expect(screen.getByText('冻结起止与期限冲突')).toBeTruthy()
    expect(screen.getByText('待补：申请人 · 姓名或名称')).toBeTruthy()
    const paragraph = screen.getByText('需复核', { exact: false, selector: 'p' })
    fireEvent.click(within(paragraph).getByRole('button', { name: '查看来源 1：原件.pdf' }))
    expect(await screen.findByText('原件第 2 页')).toBeTruthy()
    expect(screen.getByText('下载引用原件')).toBeTruthy()
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    vi.stubGlobal('fetch', vi.fn(async () => new Response('sample', { headers: { 'content-disposition': 'attachment; filename="demo.docx"' } })))
    vi.stubGlobal('URL', { createObjectURL: () => 'blob:example', revokeObjectURL: vi.fn() })
    mocks.ticket.mockResolvedValue('/demo')
    for (let i = 1; i <= 2; i++) {
      fireEvent.click(screen.getByRole('button', { name: /下载 文书.docx/ }))
      await waitFor(() => expect(click).toHaveBeenCalledTimes(i))
    }
    expect(mocks.ticket).toHaveBeenCalledTimes(2)
    expect(mocks.ticket).toHaveBeenCalledWith(expect.stringContaining(`agent/sessions/${session}/attachments/${attachment}/download`))
  })
})
