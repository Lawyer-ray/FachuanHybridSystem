import { useCallback, useEffect, useRef, useState } from 'react'
import { errMessage } from '@/lib/errors'

/**
 * 「办理」抽屉里的**异步会话**通用件：发起 → 轮询 → 把后端原话贴在行里。
 *
 * ═══ 为什么抽出来 ═══
 * 抽屉里的动作分属四个后端域（一张网立案 / 担保 / 律所 OA / 归档），回包形状
 * 三种：`{session_id, status, message}`、`{id, status, error_message}`、
 * 以及同步直接返回（归档）。放在组件里时每个域都要抄一遍 setInterval + 清理 +
 * 终态判定，四处判定词表必然会漂。这里只做一件事：**把回包摊平成
 * `{sessionId, text}`，其余交给调用点**。
 *
 * ═══ 两条纪律（都是踩过的）═══
 * 1. **终态判据必须宽松**：后端各链路的 status 词表不完全一致
 *    （running / in_progress / completed / failed / cancelled…），所以除了
 *    「出现失败或完成字样」，再加一个 3 分钟上限，免得一个卡死的会话把抽屉钉在原地。
 * 2. **同一时间只跑一件**：`session` 只有一个槽位（带 key）。这不是省事——
 *    四行同时跑四种浏览器自动化，人根本看不过来谁是谁。
 */

/** 行内运行态：`running` 为真时按钮禁点、行内显示转圈 */
export type ActionRun = { text: string; running: boolean }

/** 发起动作的归一化结果（回包形状差异在调用点摊平，不泄漏到这里） */
export type ActionStarted = {
  /** 有会话 id 才轮询；同步完成的动作（归档）不给 */
  sessionId?: number | null
  /** 首帧文案：后端已经回了什么就先显示什么，不要先编一句「已提交」 */
  text?: string
  /** 同步完成（无需轮询） */
  done?: boolean
}

/** 轮询读回包的形状：只要这几个字段，各域都有或可以没有 */
export type ActionProbeResult = {
  status?: unknown
  message?: unknown
  error_message?: unknown
  success?: unknown
}

const TERMINAL = /fail|error|cancel|complet|done|success/i

/**
 * 后端各域的 status 是**英文枚举原值**（`completed` / `in_progress` / `failed`…），
 * 直接拼进界面就是一句英文（截图里那条孤零零的 `completed` 就是这么来的）：
 * 既像系统报错，又会和下面的里程碑结论打架（脚本跑完了 ≠ 卷号已回写）。
 * 这里只做「词表 → 中文」一件事；未收录的词原样透出，不吞掉未知状态。
 */
const STATUS_LABELS: Record<string, string> = {
  completed: '已完成',
  done: '已完成',
  success: '已完成',
  succeeded: '已完成',
  running: '执行中',
  in_progress: '执行中',
  starting: '执行中',
  pending: '排队中',
  queued: '排队中',
  failed: '失败',
  error: '失败',
  cancelled: '已取消',
  canceled: '已取消',
  timeout: '超时',
}

export function statusLabel(v: unknown): string {
  const raw = typeof v === 'string' ? v.trim() : ''
  if (!raw) return ''
  return STATUS_LABELS[raw.toLowerCase()] ?? raw
}
const POLL_INTERVAL_MS = 2000
/** 90 次 × 2s = 3 分钟 */
const MAX_TICKS = 90

/** 只认字符串：回包字段是 `unknown`，`String({})` 会得到 '[object Object]' 这种垃圾文案 */
function asText(v: unknown): string {
  return typeof v === 'string' ? v : ''
}

function readProbe(s: ActionProbeResult): { text: string; done: boolean } {
  const status = asText(s.status)
  const message = asText(s.message) || asText(s.error_message)
  return {
    text: [statusLabel(status), message].filter(Boolean).join(' · ') || '运行中…',
    done: s.success === true || TERMINAL.test(status),
  }
}

export function useActionSession() {
  const [session, setSession] = useState<{ key: string; run: ActionRun } | null>(null)
  const timerRef = useRef<number | null>(null)
  useEffect(
    () => () => {
      if (timerRef.current) window.clearInterval(timerRef.current)
    },
    [],
  )

  const stop = useCallback(() => {
    if (timerRef.current) window.clearInterval(timerRef.current)
    timerRef.current = null
  }, [])

  const poll = useCallback(
    (key: string, sessionId: number, probe: (id: number) => Promise<ActionProbeResult>) => {
      let ticks = 0
      stop()
      timerRef.current = window.setInterval(() => {
        ticks += 1
        void probe(sessionId)
          .then((s) => {
            const { text, done } = readProbe(s)
            setSession({ key, run: { text, running: !done } })
            if (done || ticks > MAX_TICKS) stop()
          })
          .catch((e) => {
            setSession({ key, run: { text: errMessage(e, '查询进度失败'), running: false } })
            stop()
          })
      }, POLL_INTERVAL_MS)
    },
    [stop],
  )

  const run = useCallback(
    async (
      key: string,
      start: () => Promise<ActionStarted>,
      probe: (id: number) => Promise<ActionProbeResult>,
      /** 失败时行里显示的兜底话（各行动作不同：「提交失败」/「归档失败」） */
      fallback = '提交失败',
    ) => {
      stop()
      setSession({ key, run: { text: '正在提交…', running: true } })
      try {
        const res = await start()
        if (res.sessionId != null) {
          setSession({ key, run: { text: res.text || '已提交，正在执行…', running: true } })
          poll(key, res.sessionId, probe)
        } else {
          setSession({ key, run: { text: res.text || (res.done ? '已完成' : '已提交'), running: false } })
        }
      } catch (e) {
        setSession({ key, run: { text: errMessage(e, fallback), running: false } })
      }
    },
    [poll, stop],
  )

  /** 取某一行的运行态（key 不同就返回 null：别人的进度不该长在我这一行） */
  const statusOf = useCallback((key: string): ActionRun | null => (session?.key === key ? session.run : null), [session])

  return { run, statusOf }
}

/**
 * 两个能力单独抽成类型：分组组件（CourtActionsGroup）需要从父级接过
 * 「同一个会话槽位」而不是自己再开一个 --- 否则 OA 与法院两边可以同时跑，
 * 就违背了「同一时间只跑一件」。
 */
export type ActionRunner = ReturnType<typeof useActionSession>['run']
export type ActionStatusOf = ReturnType<typeof useActionSession>['statusOf']
