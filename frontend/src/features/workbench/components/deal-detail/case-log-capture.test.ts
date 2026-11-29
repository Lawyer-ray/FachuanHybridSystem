/**
 * 案件卡「记日志」的落库口径（纯逻辑，node 环境）。
 *
 * 钉住的是**请求形状与重复提交的边界**——这些是弹窗时代最容易回归的地方：
 * 1. 日志必须带 case_id（合同没有时间轴）；
 * 2. 第一条候选跟日志同一次请求（后端一张表两面），其余候选挂到同一案件；
 * 3. 重试只补未写入的期限，**不能再建一条日志**（时间轴上会多出用户没写过的一行）；
 * 4. 整批全失败时不能报「已写入一半」——日志没进去，重试要从头做。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({ createCaseLog: vi.fn(), createReminder: vi.fn() }))
vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  ...api,
}))

import type { CandidateRow } from '@/features/document-recognition'

import { caseLogCapture } from './case-log-capture'

function row(key: string, due = '2026-12-20T09:30'): CandidateRow {
  return {
    key,
    candidateId: null,
    checked: true,
    dueLocal: due,
    reminderType: 'hearing',
    label: key,
    contextText: '',
    content: key,
    source: 'text',
    confidence: null,
    status: 'pending',
    reminderId: null,
    reviewFlags: [],
    anchorNote: '',
    derivationLabel: '',
    defaultChecked: true,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  api.createCaseLog.mockResolvedValue({ id: 1 })
  api.createReminder.mockResolvedValue(undefined)
})

describe('caseLogCapture · 无日期', () => {
  it('直接落库：只发 case_id + content，不带 reminder 字段', async () => {
    const capture = caseLogCapture(11)
    const saved = await capture.savePlainText('与对方电话沟通，同意分期')

    expect(saved).toBe(true)
    expect(api.createCaseLog).toHaveBeenCalledWith({ caseId: 11, content: '与对方电话沟通，同意分期' })
    expect(api.createReminder).not.toHaveBeenCalled()
  })
})

describe('caseLogCapture · 有日期', () => {
  it('第一条候选跟日志同一次请求，其余挂到同一案件', async () => {
    const capture = caseLogCapture(11)
    const res = await capture.saveDatedRows([row('a'), row('b', '2027-01-05T10:00')], '收到传票', {
      retry: false,
    })

    expect(res).toEqual({ created: 2, failedKeys: [] })
    expect(api.createCaseLog).toHaveBeenCalledTimes(1)
    expect(api.createCaseLog).toHaveBeenCalledWith({
      caseId: 11,
      content: '收到传票',
      reminderType: 'hearing',
      reminderTime: '2026-12-20T09:30:00',
    })
    expect(api.createReminder).toHaveBeenCalledTimes(1)
    expect(api.createReminder).toHaveBeenCalledWith({
      reminderType: 'hearing',
      content: 'b',
      dueAt: '2027-01-05T10:00',
      caseId: 11,
    })
  })

  it('重试不再建日志，只补没写进去的期限', async () => {
    const capture = caseLogCapture(11)
    const res = await capture.saveDatedRows([row('b')], '收到传票', { retry: true })

    expect(res).toEqual({ created: 1, failedKeys: [] })
    expect(api.createCaseLog).not.toHaveBeenCalled()
    expect(api.createReminder).toHaveBeenCalledTimes(1)
  })

  it('期限写失败：已写入的计数保留，失败行交回列表重试', async () => {
    api.createReminder.mockRejectedValueOnce(new Error('第二条失败'))
    const capture = caseLogCapture(11)
    const res = await capture.saveDatedRows([row('a'), row('b'), row('c')], '收到传票', { retry: false })

    expect(res.created).toBe(2) // 日志（含 a）+ c
    expect(res.failedKeys).toEqual(['b'])
  })

  it('日志本身写失败：整批算失败，不能报「已写入一条」', async () => {
    api.createCaseLog.mockRejectedValueOnce(new Error('后端挂了'))
    const capture = caseLogCapture(11)
    const res = await capture.saveDatedRows([row('a'), row('b')], '收到传票', { retry: false })

    expect(res.created).toBe(0)
    expect(res.failedKeys).toEqual(['a', 'b'])
    expect(api.createReminder).not.toHaveBeenCalled()
  })
})
