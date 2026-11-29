/**
 * 后台清单（`GET agent/sessions/{id}/background`）：这个会话**还有多少东西在跑**。
 *
 * 为什么需要它：主会话空闲（`streaming=false`）时，后台仍在跑的东西在对话区零呈现
 * ——断线续跑的轮次（`DetachedTurn`）、子任务、任务式会话都各自在别处，律师看到的是
 * 一个「什么都没有」的对话框，于是很容易重发一遍刚问过的问题。
 *
 * 形状一律取生成物（`api-schema.d.ts` 的 `BackgroundOut` / `BackgroundItemOut`）：
 * 这两个 schema 早就在生成物里了，手写一份只会让后端加字段时前端毫无感觉。
 */

import { api } from '@/lib/api'
import type { components } from '@/types/api-schema'

/** 一条后台运行项（生成物 `BackgroundItemOut`；字段全是后端给的原样值，前端只做展示） */
export type BackgroundItem = components['schemas']['BackgroundItemOut']

/**
 * 后台运行项的来源三值：`turn` 断线续跑的轮次 / `subtask` 子任务 / `task` 任务式会话。
 *
 * 单独留一个收窄而不是直接用 `BackgroundItem['kind']`：后端该字段是纯 `str`（生成物
 * 因此是 `string`），这三个取值是 `apps/agent/services/background.py` 的实际契约。
 */
export type BackgroundKind = 'turn' | 'subtask' | 'task'

/** 后台清单响应（生成物 `BackgroundOut`；`running` = `items.length`，后端算好的同一个数） */
export type BackgroundOut = components['schemas']['BackgroundOut']

/**
 * 当前会话的后台清单。
 *
 * 失败语义：404（不是自己的会话 / 会话没了）、网络错都只当「没有清单」——
 * 调用方（store 的 `refreshBackground`）静默降级，界面不显示这一行。
 */
export function fetchBackground(sessionId: string): Promise<BackgroundOut> {
  return api.get(`agent/sessions/${sessionId}/background`).json<BackgroundOut>()
}
