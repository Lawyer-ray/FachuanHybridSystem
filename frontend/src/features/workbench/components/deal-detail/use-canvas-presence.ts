import { useEffect, useState } from 'react'

import type { CollabMember } from '@/components/shared/collab'
import { createApiClient } from '@/lib/api'

import type { FolderOwnerKind } from '../../api'

/**
 * 告诉后端「这份文件的画布现在开着」，并读回「都有谁在看」。
 *
 * ## 为什么需要它
 *
 * AI 写完盘之后，前端要把这条修订**重放进当前画布**（免整页重建）；没人在看
 * 这份文件时重放纯属浪费，而且会让 `OfficeView` 白跑一轮插件桥。后端拿不到
 * 「浏览器里有没有画布」这个事实——`EditorSession` 是持久的，律师关掉
 * 标签页之后那行还在。所以只能由前端主动登记。
 *
 * ## 为什么是心跳而不是只发一次
 *
 * 浏览器崩掉、标签页被强杀时，`beforeunload` 不一定执行。后端按 TTL（90 秒）
 * 过期，前端每 30 秒续期一次：丢一次心跳不会误判「没开」，真关了也会在 90 秒内
 * 自动收敛回「没开」。
 *
 * ## 为什么名单要单独轮询
 *
 * 心跳只回答「我在不在」，回答不了「还有谁在」。名单是另一个只读入口
 * （`GET /presence`），节奏比心跳快（12 秒）：它要让人**看见**同事刚进来，而
 * 心跳的 30 秒是为「别让后端误判没开」服务的，不该被展示需求牵着改。
 *
 * ## 失败必须静默
 *
 * 这两条都是**优化信号**，不是正确性前提（写盘永远做，见后端
 * `apps/doc_workspace/services/write_service.py`）。登记失败只意味着「这次不做重放」，读名单失败
 * 只意味着头像条停在上一轮——都不能弹错打扰律师。
 */

const HEARTBEAT_MS = 30_000
const MEMBERS_POLL_MS = 12_000

let _api: ReturnType<typeof createApiClient> | null = null
function presenceApi() {
  // 延迟创建：App 级测试会整体加载本模块，mock 的 @/lib/api 未必带 createApiClient
  _api ??= createApiClient({ prefix: '/api/v1/doc-workspace' })
  return _api
}

function push(kind: FolderOwnerKind, ownerId: number, subpath: string, open: boolean): void {
  void presenceApi()
    .post('canvas-presence', { json: { kind, owner_id: ownerId, subpath, open } })
    .catch(() => {
      /* 优化信号，失败即当作「没开画布」 */
    })
}

interface PresenceListPayload {
  items?: { user_id: number; name: string }[]
}

/** 名单没变就复用旧数组：否则每 12 秒一次 setState 会让整张文档卡白重渲。 */
function sameMembers(a: CollabMember[], b: CollabMember[]): boolean {
  return (
    a.length === b.length &&
    a.every((member, index) => String(member.id) === String(b[index]?.id) && member.name === b[index]?.name)
  )
}

async function fetchMembers(kind: FolderOwnerKind, ownerId: number, subpath: string): Promise<CollabMember[]> {
  const res = await presenceApi()
    .get('presence', { searchParams: { kind, owner_id: String(ownerId), subpath } })
    .json<PresenceListPayload>()
  return (res.items ?? []).map((item) => ({ id: item.user_id, name: item.name }))
}

/**
 * @returns 当前在场名单（进头像条）；空数组 = 没人在看，或还没读到。
 */
export function useCanvasPresence(
  kind: FolderOwnerKind,
  ownerId: number | undefined,
  subpath: string | undefined,
  enabled: boolean,
): CollabMember[] {
  const [members, setMembers] = useState<CollabMember[]>([])

  useEffect(() => {
    if (!enabled || ownerId == null || !subpath) return
    push(kind, ownerId, subpath, true)
    const timer = window.setInterval(() => push(kind, ownerId, subpath, true), HEARTBEAT_MS)
    return () => {
      window.clearInterval(timer)
      push(kind, ownerId, subpath, false)
    }
  }, [kind, ownerId, subpath, enabled])

  useEffect(() => {
    if (!enabled || ownerId == null || !subpath) {
      // 换文件 / 关卡片：上一份文件的名单必须立刻消失，否则头像条会张冠李戴
      setMembers([])
      return
    }
    let cancelled = false
    const pull = () => {
      void fetchMembers(kind, ownerId, subpath)
        .then((next) => {
          if (!cancelled) setMembers((prev) => (sameMembers(prev, next) ? prev : next))
        })
        .catch(() => {
          /* 名单是展示信号：读不到就停在上一轮，不弹错 */
        })
    }
    pull()
    const timer = window.setInterval(pull, MEMBERS_POLL_MS)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [kind, ownerId, subpath, enabled])

  return members
}
