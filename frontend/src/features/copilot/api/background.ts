/**
 * 后台清单（`GET agent/sessions/{id}/background`）：这个会话**还有多少东西在跑**。
 *
 * 为什么需要它：主会话空闲（`streaming=false`）时，后台仍在跑的东西在对话区零呈现
 * ——断线续跑的轮次（`DetachedTurn`）、子任务、任务式会话都各自在别处，律师看到的是
 * 一个「什么都没有」的对话框，于是很容易重发一遍刚问过的问题。
 *
 * 类型**手写在本地**而不是来自 `api-schema.d.ts`：这个端点由后端另一条 lane 同批
 * 落地，而 `openapi.json` / `api-schema.d.ts` 是生成物（主会话统一刷，前端不跑
 * `npm run gen:api`）。形状按后端冻结契约写死，见
 * `backend/apps/agent/schemas/session_schemas.py` 的 `BackgroundOut`。
 */

import { api } from '@/lib/api'

/** 一条后台运行项的来源：`turn` 断线续跑的轮次 / `subtask` 子任务 / `task` 任务式会话 */
export type BackgroundKind = 'turn' | 'subtask' | 'task'

/** 一条后台运行项（字段全是后端给的原样值，前端只做展示） */
export interface BackgroundItem {
  kind: BackgroundKind
  /** turn → `run_id`；subtask → 子任务主键；task → `session.task_id` */
  id: string
  /** 给律师看的一句话（断线续跑带轮次号，子任务是 prompt 前 60 字） */
  label: string
  /** `running` / `queued`（后端状态原样透传） */
  status: string
  /** 跑它的后端 kind（`pi` / `dsh` …）；空串 = 该来源没有后端归属 */
  agent: string
  /** 开始时刻（ISO 8601）；空串 = 未知，界面据此不显示「已跑时长」 */
  started_at: string
}

export interface BackgroundOut {
  session_id: string
  items: BackgroundItem[]
  /** = `items.length`（后端算好的同一个数，前端展示只用 items） */
  running: number
}

/**
 * 当前会话的后台清单。
 *
 * 失败语义：404（不是自己的会话 / 会话没了）、网络错都只当「没有清单」——
 * 调用方（store 的 `refreshBackground`）静默降级，界面不显示这一行。
 */
export function fetchBackground(sessionId: string): Promise<BackgroundOut> {
  return api.get(`agent/sessions/${sessionId}/background`).json<BackgroundOut>()
}
