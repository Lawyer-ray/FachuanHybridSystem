/**
 * SSE 流事件类型（自动生成——python -m apps.agent.sse_types --ts）
 * 后端单一来源：apps/agent/sse_types.py；修改须同步重新生成。
 *
 * 生成器是**反射**而不是手写模板：字段名与可选性只有 pydantic 一个来源。
 * 改契约请改 pydantic 模型再重跑上面那条命令，不要手改本文件
 * （CI 的 test_sse_contract_same_source.py 会逐字节比对）。
 */

export type AgentStreamEvent =
  | {
    type: 'meta'
    run_id?: string
    agent?: string
    parent_run_id?: string
    session_id: string
    agents?: string[]
  }
  | {
    type: 'activity'
    run_id?: string
    agent?: string
    parent_run_id?: string
    status: string
    agents?: string[]
    position?: number
    work?: {
      topic: string
      steps: ({
        label: string
        state: 'pending' | 'received' | 'check'
      })[]
      artifacts: {
        artifact_id: string
        filename: string
        size: number
      }[]
      quotes: {
        cite_no: number
        quote: string
      }[]
      renewal?: {
        dates?: string[]
        conflicts?: string[]
        missing?: string[]
        blocked?: boolean
        degraded?: boolean
      }
      notice?: string
      resumed?: boolean
    }
    reason?: string
  }
  | {
    type: 'delta'
    run_id?: string
    agent?: string
    parent_run_id?: string
    content: string
  }
  | {
    type: 'thinking'
    run_id?: string
    agent?: string
    parent_run_id?: string
    content: string
  }
  | {
    type: 'tool_call'
    run_id?: string
    agent?: string
    parent_run_id?: string
    tool_call_id: string
    name: string
    arguments?: unknown
    status?: '' | 'running' | 'paused'
  }
  | {
    type: 'tool_result'
    run_id?: string
    agent?: string
    parent_run_id?: string
    tool_call_id: string
    name: string
    result?: string
    is_error?: boolean
  }
  | {
    type: 'tool_cancelled'
    run_id?: string
    agent?: string
    parent_run_id?: string
    tool_call_id: string
    name?: string
    reason?: string
  }
  | {
    type: 'approval_request'
    run_id?: string
    agent?: string
    parent_run_id?: string
    approval_id: string
    tool_name: string
    tool_args?: Record<string, unknown>
    message?: string
    risk_level?: string
    needs_second_confirmation?: boolean
  }
  | {
    type: 'usage'
    run_id?: string
    agent?: string
    parent_run_id?: string
    output_tokens: number
    input_tokens?: number
    cache_read_tokens?: number
    cache_write_tokens?: number
  }
  | {
    type: 'question_request'
    run_id?: string
    agent?: string
    parent_run_id?: string
    question_id: string
    questions?: {
      id: string
      question: string
      context?: string
      options?: {
        label: string
        description?: string
      }[]
      allow_freeform?: boolean
      allow_multiple?: boolean
      allow_comment?: boolean
    }[]
    timeout_seconds?: number
  }
  | {
    type: 'ui_action'
    run_id?: string
    agent?: string
    parent_run_id?: string
    call_id: string
    action: string
    arguments: Record<string, unknown>
    route?: string
    sequence?: number
    batch_id?: string
    batch_index?: number
  }
  | {
    type: 'ui_snapshot_request'
    run_id?: string
    agent?: string
    parent_run_id?: string
    request_id: string
    page?: string
    timeout_seconds?: number
  }
  | {
    type: 'device_tool_call'
    run_id?: string
    agent?: string
    parent_run_id?: string
    call_id: string
    tool_name: string
    tool_args: Record<string, unknown>
    requires_approval?: boolean
  }
  | {
    type: 'compaction'
    run_id?: string
    agent?: string
    parent_run_id?: string
    phase: 'start' | 'end'
  }
  | {
    type: 'citations'
    run_id?: string
    agent?: string
    parent_run_id?: string
    citations?: ({
      cite_no: number
      kind: 'case' | 'contract' | 'statute' | 'judgment' | 'file'
      ref_id?: number
      name: string
      page?: number
      clause?: string
      chunk_id?: number
      attachment_id?: string
      text?: string
    })[]
  }
  | {
    type: 'error'
    run_id?: string
    agent?: string
    parent_run_id?: string
    message: string
    code?: string
    scope?: 'account' | 'model' | 'request' | 'tool' | 'unknown'
    detail?: Record<string, unknown>
  }
  | {
    type: 'unknown'
    run_id?: string
    agent?: string
    parent_run_id?: string
    raw?: Record<string, unknown>
  }
  | {
    type: 'done'
    run_id?: string
    agent?: string
    parent_run_id?: string
    session_id: string
    agents?: string[]
    message_id?: number
    finish_reason?: 'ok' | 'degraded' | 'error' | 'cancelled'
    context_used_tokens?: number
    context_total_tokens?: number
  }
