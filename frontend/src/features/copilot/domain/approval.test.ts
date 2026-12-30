import { describe, expect, it } from 'vitest'

import {
  APPROVAL_CRITICAL_WINDOW_S,
  APPROVAL_OFFLINE_WINDOW_S,
  APPROVAL_WINDOW_S,
  approvalWindowSec,
  base64DecodedBytes,
  formatApprovalArgs,
  isExpiredOfflineItem,
  isIrreversibleWriteTool,
  pendingItemToApproval,
  previewToolArgs,
  requiresFullReadAck,
  taskBadge,
} from './approval'

describe('审批倒计时口径', () => {
  it('窗口常量与后端 approval.py 同步：在线 300 / 紧急 900 / 离线 7200', () => {
    expect(APPROVAL_WINDOW_S).toBe(300)
    expect(APPROVAL_CRITICAL_WINDOW_S).toBe(900)
    expect(APPROVAL_OFFLINE_WINDOW_S).toBe(7200)
  })

  it('approvalWindowSec：离线优先，其次按风险等级取紧急窗口', () => {
    expect(approvalWindowSec(undefined)).toBe(APPROVAL_WINDOW_S)
    expect(approvalWindowSec('high')).toBe(APPROVAL_WINDOW_S)
    expect(approvalWindowSec('critical')).toBe(APPROVAL_CRITICAL_WINDOW_S)
    // 离线挂起不论等级一律两小时（后台任务无人可问）
    expect(approvalWindowSec('critical', true)).toBe(APPROVAL_OFFLINE_WINDOW_S)
    expect(approvalWindowSec('low', true)).toBe(APPROVAL_OFFLINE_WINDOW_S)
  })

  it('isExpiredOfflineItem：超出 7200s 才算超期，坏日期按未超期兜底', () => {
    const created = new Date('2026-10-23T10:00:00Z')
    const base = { approval_id: 'x', session_id: 's', tool_name: 't', tool_args: {}, risk_level: 'high', created_at: created.toISOString() }
    expect(isExpiredOfflineItem(base, created.getTime() + 7200 * 1000)).toBe(false)
    expect(isExpiredOfflineItem(base, created.getTime() + 7200 * 1000 + 1)).toBe(true)
    // 坏日期：宁多留一张卡也不误杀
    expect(isExpiredOfflineItem({ ...base, created_at: '不是日期' }, Date.now())).toBe(false)
  })
})

describe('离线待审项 → 审批卡', () => {
  it('字段映射 + offline 标记；created_at 坏值退回当前时间', () => {
    const item = {
      approval_id: 'off-1',
      session_id: 't-9',
      tool_name: 'mcp__fachuan__delete_case',
      tool_args: { case_id: 1 },
      risk_level: 'high',
      created_at: '2026-10-23T10:00:00Z',
    }
    expect(pendingItemToApproval(item)).toEqual({
      approvalId: 'off-1',
      toolName: 'mcp__fachuan__delete_case',
      toolArgs: { case_id: 1 },
      message: '',
      receivedAt: new Date('2026-10-23T10:00:00Z').getTime(),
      riskLevel: 'high',
      offline: true,
      // 归属必须穿到卡片模型：补拉列表是「全部会话」的，丢了它就无法按会话过滤
      sessionId: 't-9',
    })
    // 服务端没给 session_id 时回落调用方传入的当前会话
    expect(
      pendingItemToApproval({ ...item, session_id: '' }, 's-fallback').sessionId,
    ).toBe('s-fallback')
    expect(pendingItemToApproval({ ...item, created_at: '坏日期' }).receivedAt).toBeGreaterThan(0)
  })

  it('tool_args 缺失兜底成空对象（审批卡渲染不炸）', () => {
    const r = pendingItemToApproval({
      approval_id: 'a',
      session_id: 's',
      tool_name: 't',
      risk_level: 'low',
      created_at: '2026-10-23T10:00:00Z',
    } as never)
    expect(r.toolArgs).toEqual({})
  })
})

describe('展示归一', () => {
  it('previewToolArgs 空对象为空串、超长截断', () => {
    expect(previewToolArgs({})).toBe('')
    expect(previewToolArgs(undefined)).toBe('')
    expect(previewToolArgs({ a: 1 })).toBe('{"a":1}')
    expect(previewToolArgs({ k: 'x'.repeat(200) }, 50).endsWith('…')).toBe(true)
  })

  it('formatApprovalArgs 不截断文本字段（超过 160 字也完整保留）', () => {
    const replacement = `${'甲方应按期支付。'.repeat(30)}【改写结尾】`
    const result = formatApprovalArgs({ subpath: 'a.docx', original: '不超过', replacement })
    expect(replacement.length).toBeGreaterThan(160)
    expect(result.display).toBe(JSON.stringify({ subpath: 'a.docx', original: '不超过', replacement }, null, 2))
    expect(result.display).toContain('【改写结尾】')
    expect(result.hasBase64).toBe(false)
  })

  it('formatApprovalArgs 只把超长 base64 折成字节摘要，可展开原文', () => {
    const rawBase64 = 'A'.repeat(200)
    const result = formatApprovalArgs({
      filename: 'a.pdf',
      file_content_base64: rawBase64,
      files: [{ filename: 'b.pdf', base64: rawBase64 }],
    })
    expect(result.hasBase64).toBe(true)
    expect(result.display).toContain('[base64 150 字节]')
    expect(result.display).not.toContain(rawBase64)
    expect(result.raw).toContain(rawBase64)
    // 大小写/短值/非 base64 键均不折叠
    const short = formatApprovalArgs({ base64: 'QUJD' })
    expect(short.hasBase64).toBe(false)
  })

  it('base64DecodedBytes 非法串返回 null，合法串按 RFC 4648 估算字节数', () => {
    expect(base64DecodedBytes('QUJD')).toBe(3)
    expect(base64DecodedBytes('QUJDRA==')).toBe(4)
    expect(base64DecodedBytes('A')).toBeNull()
    expect(base64DecodedBytes('not base64!')).toBeNull()
  })

  it('不可逆写工具与技能/记忆写工具要求勾选已读全文', () => {
    for (const name of [
      'rewrite_folder_file',
      'apply_document_revisions',
      'add_document_comments',
      'create_folder_file',
      'upload_contract_for_review',
      'upload_invoices',
      'execute_court_filing',
      'batch_create_cases',
      'confirm_project_fact',
    ]) {
      expect(isIrreversibleWriteTool(name)).toBe(true)
      expect(requiresFullReadAck(name)).toBe(true)
    }
    for (const name of ['delete_file', 'list_cases', 'save_user_skill', 'remember', 'restore_memory']) {
      expect(isIrreversibleWriteTool(name)).toBe(false)
    }
    expect(requiresFullReadAck('save_user_skill')).toBe(true)
    expect(requiresFullReadAck('remember')).toBe(true)
    expect(requiresFullReadAck('restore_memory')).toBe(false)
  })

  it('taskBadge：任务态映射到 label + 语义色档，非任务态为 null', () => {
    expect(taskBadge('queued')).toEqual({ label: '排队中', tone: 'yellow' })
    expect(taskBadge('running')).toEqual({ label: '运行中', tone: 'blue' })
    expect(taskBadge('succeeded')).toEqual({ label: '已完成', tone: 'green' })
    expect(taskBadge('failed')).toEqual({ label: '失败', tone: 'red' })
    expect(taskBadge('cancelled')).toEqual({ label: '已取消', tone: 'neutral' })
    expect(taskBadge(undefined)).toBeNull()
    expect(taskBadge('')).toBeNull()
  })
})
